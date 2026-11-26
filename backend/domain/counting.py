from fastapi import HTTPException

from core.audit import record
from core.db import transaction
from core.queueing import epoch, note_prober, remember, result, submit
from domain.evidence_tables import counts, issues, recounts
from domain.labels import CaseState, IssueState, RecountState
from domain.learning import FEATURES
from domain.manifest import cases, placements
from domain.readback import one
from domain.recounting import find as recount_for
from domain.recounting import readings_match

RATIOS = FEATURES[3:]
WAITING = (RecountState.QUEUED, RecountState.CLAIMED)


def check(item, form, placement):
    if item['state'] != CaseState.AT_TABLE:
        raise HTTPException(409, '独占箱码尚未交台、撞码锁定或已经结单')
    if not 0 <= form['return_count'] <= form['table_count'] <= placement['outbound_count']:
        raise HTTPException(409, '出借、台面与回收数量必须逐段不增')


def probe(form, user):
    with transaction() as conn:
        placement = one(conn, placements, form.placement_code)
        item = one(conn, cases, placement['case_code'])
        raw = form.model_dump()
        check(item, raw, placement)
        ticket = recount_for(conn, placement['code'])
        if ticket and ticket['state'] in WAITING:
            raise HTTPException(409, '该箱在等换人盲复点，复点读数交回后再重算')
        if ticket and ticket['state'] == RecountState.RECORDED and not readings_match(ticket, raw):
            raise HTTPException(409, '请按复点员交回的读数重算')
        stamped = epoch(placement['code'])
        out = placement['outbound_count']
        capacity = item['capacity']
        inputs = {'outbound_delta': (capacity - out) / capacity,
                  'table_delta': (out - form.table_count) / capacity,
                  'return_delta': (form.table_count - form.return_count) / capacity,
                  **{name: raw[name] for name in RATIOS},
                  'placement_code': placement['code'], 'epoch': stamped}
    queued = submit(user, {'counts': raw, 'features': inputs})
    remember(placement['code'], queued['token'], user['sub'], stamped)
    note_prober(placement['code'], user['sub'])
    return queued


def certify(form, user):
    job = result(user, form.token)
    raw = job['input']['counts']
    label = job['result']
    token_epoch = int(job['input']['features'].get('epoch', 0))
    with transaction() as conn:
        placement = one(conn, placements, raw['placement_code'])
        item = one(conn, cases, placement['case_code'], lock=True)
        check(item, raw, placement)
        ticket = recount_for(conn, placement['code'])
        missing = item['capacity'] - raw['return_count']
        if ticket and ticket['state'] in WAITING:
            raise HTTPException(409, '该箱在等换人盲复点，复点读数交回后再签入')
        if ticket and ticket['state'] == RecountState.RECORDED:
            if token_epoch < (ticket['recorded_epoch'] or 0):
                raise HTTPException(409, '复点读数入账后旧建议已失效，请按复点读数重算后再签入')
            if not readings_match(ticket, raw):
                raise HTTPException(409, '签入读数须等于复点员交回的读数')
        elif missing:
            raise HTTPException(409, '缺件箱须先完成换人盲复点再签入')
        conn.execute(counts.insert().values(code=form.code, **raw, missing=missing,
            model_segment=label['model_segment'], votes=label['votes'], compute_token=form.token,
            signed_by=user['sub']))
        if ticket:
            conn.execute(recounts.update().where(recounts.c.code == ticket['code']).values(
                state=RecountState.SIGNED, signed_frame=form.code))
        if missing:
            code = 'LOSS-' + form.code[:21]
            conn.execute(issues.insert().values(code=code, case_code=item['code'],
                placement_code=placement['code'], frame_code=form.code,
                category='count_loss', state=IssueState.OPEN))
            state = CaseState.LOCKED
        else:
            state = CaseState.CLOSED
        conn.execute(cases.update().where(cases.c.code == item['code']).values(state=state))
        record(conn, user, f'capture:{form.code}:{missing}')
        return one(conn, counts, form.code)
