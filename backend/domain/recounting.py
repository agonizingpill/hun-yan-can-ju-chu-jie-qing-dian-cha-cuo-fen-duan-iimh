from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from core.audit import record
from core.db import transaction
from core.queueing import advance, probers, suggestion
from domain.evidence_tables import recounts
from domain.labels import CaseState, RecountState, Segment
from domain.manifest import banquet_tables, cases, placements
from domain.readback import all_rows, one

SHORTAGE_SEGMENTS = (Segment.OUTBOUND, Segment.TABLE, Segment.COLLECTION)
# 交读数前对复点员隐藏：原读数、原建议段与票比
HIDDEN = ('first_table_count', 'first_return_count', 'first_segment', 'first_votes')
READINGS = ('table_count', 'return_count', 'covered_ratio', 'blur_share', 'edge_overlap', 'handoff_gap')


def tally(votes):
    """三个缺件段里最高两项票比之差，越小越先派。"""
    scores = sorted((float(votes.get(str(segment), 0)) for segment in SHORTAGE_SEGMENTS), reverse=True)
    return round(scores[0] - scores[1], 12)


def code_for(placement_code):
    return 'RC-' + placement_code


def find(conn, placement_code):
    rows = all_rows(conn, recounts, recounts.c.placement_code == placement_code)
    return rows[0] if rows else None


def readings_match(ticket, raw):
    return all(ticket[key] == raw[key] for key in READINGS)


def show(ticket):
    """交读数前隐藏原读数与建议，入账后一并揭示。"""
    visible = dict(ticket)
    if ticket['state'] in (RecountState.QUEUED, RecountState.CLAIMED):
        for key in HIDDEN:
            visible.pop(key, None)
    fresh = suggestion(ticket['placement_code'])
    visible['can_sign'] = (ticket['state'] == RecountState.RECORDED
                           and ticket['recorded_epoch'] is not None
                           and fresh is not None
                           and fresh['epoch'] >= ticket['recorded_epoch'])
    visible['waiting'] = ticket['state'] in (RecountState.QUEUED, RecountState.CLAIMED)
    return visible


def open_from_suggestion(payload, label, owner):
    """模型判出缺件时为该箱开一张盲复点单；同一箱只开一张。"""
    raw = payload['counts']
    with transaction() as conn:
        placement = one(conn, placements, raw['placement_code'])
        item = one(conn, cases, placement['case_code'])
        if item['state'] != CaseState.AT_TABLE:
            return None
        if item['capacity'] - raw['return_count'] <= 0:
            return None
        existing = find(conn, placement['code'])
        if existing:
            return existing
        values = {'code': code_for(placement['code']), 'placement_code': placement['code'],
                  'table_code': placement['table_code'], 'state': RecountState.QUEUED,
                  'source_by': owner, 'priority_gap': tally(label['votes']),
                  'first_table_count': raw['table_count'], 'first_return_count': raw['return_count'],
                  'first_segment': label['model_segment'], 'first_votes': label['votes'],
                  'created_at': datetime.now(timezone.utc)}
        try:
            with conn.begin_nested():
                conn.execute(recounts.insert().values(**values))
        except IntegrityError:
            return find(conn, placement['code'])
        record(conn, {'sub': owner}, 'recount_open:' + values['code'])
        return one(conn, recounts, values['code'])


def queue(conn):
    rows = all_rows(conn, recounts, recounts.c.state == RecountState.QUEUED)
    rows.sort(key=lambda row: (row['priority_gap'], row['created_at'], row['code']))
    return rows


def board():
    with transaction() as conn:
        rows = all_rows(conn, recounts)
        placements_by_code = {line['code']: line for line in all_rows(conn, placements)}
        claimed = [row for row in rows if row['state'] == RecountState.CLAIMED]
        head = None
        if not claimed:
            pending = queue(conn)
            head = pending[0]['code'] if pending else None
        rows.sort(key=lambda row: (row['state'] != RecountState.QUEUED,
                                   row['priority_gap'], row['created_at'], row['code']))
        visible = []
        for row in rows:
            item = show(row)
            line = placements_by_code.get(row['placement_code'])
            item['case_code'] = line['case_code'] if line else None
            item['outbound_count'] = line['outbound_count'] if line else None
            item['available'] = row['state'] == RecountState.QUEUED and row['code'] == head
            visible.append(item)
        return {'tickets': visible, 'claimed': claimed[0]['code'] if claimed else None}


def independent(ticket, user):
    """复点须换人：原读数人，或为该箱算过建议的人都不得复点。"""
    return user['sub'] != ticket['source_by'] and user['sub'] not in probers(ticket['placement_code'])


def claim(code, user):
    with transaction() as conn:
        seed = one(conn, recounts, code)
        one(conn, banquet_tables, seed['table_code'], lock=True)
        placement = one(conn, placements, seed['placement_code'])
        one(conn, cases, placement['case_code'], lock=True)
        ticket = one(conn, recounts, code, lock=True)
        if ticket['state'] == RecountState.CLAIMED and ticket['claimed_by'] == user['sub']:
            return show(ticket)
        if ticket['state'] != RecountState.QUEUED:
            raise HTTPException(409, '该复点单已被领走或已交回读数')
        if not independent(ticket, user):
            raise HTTPException(409, '复点须换人，原读数人员不能自领')
        if all_rows(conn, recounts, recounts.c.state == RecountState.CLAIMED):
            raise HTTPException(409, '已有复点单在外，等读数交回后再领')
        pending = queue(conn)
        if pending and pending[0]['code'] != code:
            raise HTTPException(409, '票差更小的箱还没派，按顺序领单')
        claim_now = datetime.now(timezone.utc)
        try:
            with conn.begin_nested():
                taken = conn.execute(recounts.update().where(
                    recounts.c.code == code, recounts.c.state == RecountState.QUEUED).values(
                    state=RecountState.CLAIMED, claimed_by=user['sub'], claimed_at=claim_now)).rowcount
        except IntegrityError:
            raise HTTPException(409, '已有复点单在外，等读数交回后再领')
        if not taken:
            raise HTTPException(409, '该复点单已被别人领走')
        record(conn, user, 'recount_claim:' + code)
        return show(one(conn, recounts, code))


def record_reading(code, form, user):
    values = {key: getattr(form, key) for key in READINGS}
    with transaction() as conn:
        seed = one(conn, recounts, code)
        one(conn, banquet_tables, seed['table_code'], lock=True)
        placement = one(conn, placements, seed['placement_code'])
        one(conn, cases, placement['case_code'], lock=True)
        ticket = one(conn, recounts, code, lock=True)
        if ticket['state'] == RecountState.RECORDED and ticket['claimed_by'] == user['sub']:
            if readings_match(ticket, values):
                return show(ticket)
            raise HTTPException(409, '该复点单已交回读数，不能覆盖')
        if ticket['state'] != RecountState.CLAIMED:
            raise HTTPException(409, '复点单不在待交读数状态')
        if ticket['claimed_by'] != user['sub']:
            raise HTTPException(409, '只有领单人可交回复点读数')
        if not independent(ticket, user):
            raise HTTPException(409, '复点须换人')
        if not 0 <= form.return_count <= form.table_count <= placement['outbound_count']:
            raise HTTPException(409, '宴台与回收读数必须逐段不增且不超过出借数')
        # 先推进建议代次，交读数之前签发的建议全部作废
        recorded_epoch = advance(ticket['placement_code'])
        conn.execute(recounts.update().where(recounts.c.code == code).values(
            **values, state=RecountState.RECORDED,
            recorded_epoch=recorded_epoch, recorded_at=datetime.now(timezone.utc)))
        record(conn, user, f'recount_record:{code}:{form.table_count}:{form.return_count}')
        return show(one(conn, recounts, code))
