import json
from pathlib import Path
from traceback import print_exc

from core.queueing import QUEUE, broker
from domain.learning import calculate
from domain.recounting import open_from_suggestion

pulse = Path('/tmp/compute-heartbeat')


def process(item):
    """算完一条队列请求，返回写入结果凭证的记录。"""
    job = json.loads(item)
    status = {'owner': job['owner'], 'input': job['input']}
    try:
        label = calculate(job['input'])
        status.update(status='ready', result=label)
        try:
            ticket = open_from_suggestion(job['input'], label, job['owner'])
            if ticket:
                status['recount'] = {'code': ticket['code'], 'state': ticket['state']}
        except Exception:
            print_exc()
    except ValueError as exc:
        status.update(status='rejected', detail=str(exc))
    except Exception:
        print_exc()
        status.update(status='rejected', detail='计算失败，请检查输入和 worker 日志')
    with broker.pipeline() as pipe:
        pipe.set(f'compute:{job["token"]}', json.dumps(status, allow_nan=False), ex=86400)
        pipe.lrem(f'{QUEUE}:processing', 1, item)
        pipe.execute()
    return status


def serve():
    while True:
        broker.ping()
        pulse.touch()
        item = broker.blmove(QUEUE, f'{QUEUE}:processing', timeout=2, src='LEFT', dest='RIGHT')
        if item is None:
            continue
        process(item)
        pulse.touch()


if __name__ == '__main__':
    for raw in broker.lrange(f'{QUEUE}:processing', 0, -1):
        with broker.pipeline() as pipe:
            pipe.lpush(QUEUE, raw)
            pipe.lrem(f'{QUEUE}:processing', 1, raw)
            pipe.execute()
    serve()
