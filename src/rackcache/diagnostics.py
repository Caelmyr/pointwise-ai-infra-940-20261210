"""Exercises for the ordinary cache transport and its framing assumptions."""
import random
import statistics
import time
import tracemalloc
from contextlib import closing

from . import app
from .wire import service as wire


def cut(data, width):
    for start in range(0, len(data), width):
        yield data[start:start + width]


def decode(pieces):
    checkpoint = wire.initial_checkpoint()
    pages = []
    for part in pieces:
        checkpoint, records = wire.feed(checkpoint, part)
        pages.extend(records)
    wire.require_sealed(checkpoint)
    return checkpoint, pages


def sample_payload(count):
    return wire.encode([(index % 16, bytes([index % 256] * 8).hex()) for index in range(count)])


def principal_demo(path, width):
    if not 1 <= width <= 16384:
        raise ValueError('chunk width must be within 1..16384')
    data = wire.encode([(0, '0102030405060708'), (2, '0000000000000000')])
    run_id = f'demo-{time.time_ns()}'
    with closing(app.connect(path)) as db:
        def execute(command, **values):
            return app.call(db, command, values)

        execute('open', tape=run_id, model='sparrow')
        offset = 0
        for block in cut(data, width):
            execute('append', tape=run_id, offset=offset, block=block)
            offset += len(block)
        capture = execute('capture', tape=run_id, capture=run_id)
        bundle = execute('pack', bundle=run_id, mode='image', capture=run_id)
        execute('node', node=run_id, model='sparrow', profile='legacy')
        receipt = execute('install', ticket=run_id, bundle=run_id, node=run_id)
        probe = execute('probe', job=run_id, node=run_id, slots=[0, 2])
        return {'tape': execute('upload-status', tape=run_id), 'capture': capture,
                'bundle': bundle, 'receipt': receipt, 'probe': probe}


def bench(records, width, rounds):
    if not 1 <= records <= 65536 or not 1 <= rounds <= 30 or not 1 <= width <= 16384:
        raise ValueError('records, chunk width or rounds outside diagnostic limits')
    data = sample_payload(records)
    elapsed = []
    tracemalloc.start()
    try:
        for _ in range(rounds):
            start = time.perf_counter()
            summary = wire.scan_blocks(cut(data, width))
            elapsed.append(time.perf_counter() - start)
            assert summary['records'] == records
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    p95_index = (95 * len(elapsed) + 99) // 100 - 1
    return {'records': records, 'bytes': len(data), 'rounds': rounds, 'chunk_bytes': width,
            'pages_per_second': records / statistics.mean(elapsed),
            'p95_ms': sorted(elapsed)[p95_index] * 1000, 'peak_bytes': peak}


def fuzz(rounds, seed):
    if not 1 <= rounds <= 10000:
        raise ValueError('rounds must be within 1..10000')
    rng = random.Random(seed)
    data = sample_payload(23)
    baseline = decode([data])
    for case in range(rounds):
        ends = sorted(rng.sample(range(1, len(data)), rng.randrange(1, len(data))))
        if decode(data[a:b] for a, b in zip([0, *ends], [*ends, len(data)])) != baseline:
            raise ValueError(f'chunk mismatch at trial {case} and seed {seed}')
    return {'trials': rounds, 'seed': seed, 'bytes': len(data), 'pages': len(baseline[1]), 'status': 'equal'}
