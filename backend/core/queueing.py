import json
from uuid import uuid4

from fastapi import HTTPException
from redis import Redis

from core.config import REDIS_URL

broker = Redis.from_url(REDIS_URL, decode_responses=True)
QUEUE = 'compute_requests'
SUGGESTION_KEY = 'count-suggestion:'
EPOCH_KEY = 'count-epoch:'
PROBER_KEY = 'count-probers:'


def epoch(placement_code):
    value = broker.get(EPOCH_KEY + placement_code)
    return int(value) if value is not None else 0


def advance(placement_code):
    """推进建议代次，此前签发的建议随即失效；晚到的旧建议也签不进去。"""
    value = broker.incr(EPOCH_KEY + placement_code)
    broker.delete(SUGGESTION_KEY + placement_code)
    return int(value)


def remember(placement_code, token, owner, epoch_value=None):
    """每个箱只保留一份有效建议；比现有建议更旧的晚到结果不会覆盖它。"""
    value = epoch(placement_code) if epoch_value is None else epoch_value
    item = {'token': token, 'owner': owner, 'epoch': value}
    existing = suggestion(placement_code)
    if existing is not None and existing['epoch'] > value:
        return existing
    broker.set(SUGGESTION_KEY + placement_code, json.dumps(item), ex=86400)
    return item


def suggestion(placement_code):
    raw = broker.get(SUGGESTION_KEY + placement_code)
    return json.loads(raw) if raw else None


def note_prober(placement_code, owner):
    """记下曾为该箱算过建议的人，复点须排除他们。"""
    broker.sadd(PROBER_KEY + placement_code, owner)
    broker.expire(PROBER_KEY + placement_code, 86400)


def probers(placement_code):
    return set(broker.smembers(PROBER_KEY + placement_code))


def submit(user, payload):
    token = uuid4().hex
    item = {'token': token, 'owner': user['sub'], 'input': payload}
    with broker.pipeline() as pipe:
        pipe.set(f'compute:{token}', json.dumps({'owner': user['sub'], 'status': 'queued'}), ex=86400)
        pipe.rpush(QUEUE, json.dumps(item))
        pipe.execute()
    return {'token': token, 'status': 'queued'}


def view(user, token):
    raw = broker.get(f'compute:{token}')
    if raw is None:
        raise HTTPException(404, detail='计算任务不存在或已过期')
    record = json.loads(raw)
    if record['owner'] != user['sub'] and user['role'] != 'reviewer':
        raise HTTPException(403, detail='仅提交人和复核员可查看计算')
    return {k: v for k, v in record.items() if k != 'owner'}


def result(user, token):
    data = view(user, token)
    if data['status'] != 'ready':
        raise HTTPException(409, detail='等待计算完成后再提交')
    return data
