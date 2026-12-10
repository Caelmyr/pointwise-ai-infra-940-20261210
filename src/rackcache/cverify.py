"""Rerunnable end-to-end acceptance for compressed KP1-C tapes.

Walks the exact duty scenario from the task brief against a real SQLite
database through the same ``app.call`` entry point used by the CLI and HTTP
service:

* builds the compressed tape (two F lines in member 1, one isolatable bad
  member, the overlapping completing slice, and a real all-zero page);
* uploads it in arbitrary small chunks, seals it and checks the assembled
  pages, provenance ranges and quarantine record;
* proves whole-tape / byte-at-a-time / random-split uploads and reopen-resume
  at every C framing stop produce identical sealed evidence;
* runs the fragment-overlay auto dispatch once per source tape and proves
  rename/repeat cannot sign a second artifact;
* registers an empty legacy node and a modern node preheated with page 1;
  installs the same artifact to both and probes the real bytes;
* builds the ``ff05060708`` counterexample and verifies Z count stays 4 while
  slot 0 becomes a conflict and cannot be delivered;
* evicts page 0 on the modern node, restarts the database, repairs exactly
  page 0 from the original receipt (with idempotent replay and negative
  attempts for page 1 / the other node / a live slot), and re-probes.

Run with ``PYTHONPATH=src python3 -m rackcache verify-c`` or
``python3 scripts/verify_c_tape.py``.  Standard library only, offline.
"""
import json
import random
import tempfile
import zlib
from contextlib import closing
from pathlib import Path

from . import app

MODEL = 'sparrow'
MAIN_TAPE = 'c-shift'
MAIN_SEAL = 'c-seal'
MAIN_BUNDLE = 'c-dispatch-v1'
LEGACY_NODE = 'legacy-rack'
MODERN_NODE = 'modern-rack'
MODERN_TICKET = 'load-modern'
LEGACY_TICKET = 'load-legacy'
PLAIN_TAPE = 'plain-shift'
PLAIN_SEAL = 'plain-seal'
PLAIN_BUNDLE = 'plain-image'
PLAIN_TICKET = 'load-legacy-plain'
REPAIR_REQUEST = 'repair-page0-1'

EXPECTED_PAGE0 = '0102030405060708'
EXPECTED_PAGE1_WARM = 'aabbccddeeff0011'
EXPECTED_PAGE2_ZERO = '0000000000000000'


class AcceptanceError(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise AcceptanceError(message)


def call(db, operation, **arguments):
    return app.call(db, operation, arguments)


def z_member(payload):
    return zlib.compress(payload)


def c_record(member):
    if type(member) is not bytes or not 1 <= len(member) <= 512:
        raise ValueError('C member length must be 1..512')
    return b'C %d\n' % len(member) + member + b'\n'


def build_main_tape():
    """Return ``(tape, roles)`` with the original-byte ranges of each C."""
    members = [
        ('member-1', z_member(b'F 0 0 0102030405\nF 1 0 aabb\n')),
        ('bad-truncated', zlib.compress(b'F 0 0 01020304\n')[:-4]),
        ('member-2', z_member(b'F 0 3 0405060708\n')),
        ('member-3-zero', z_member(b'F 2 0 0000000000000000\n')),
    ]
    parts = [b'KP1\n']
    roles = []
    position = len(parts[0])
    for role, member in members:
        record = c_record(member)
        header_end_in_record = record.index(b'\n') + 1
        body_start = position + header_end_in_record
        body_end = body_start + len(member)
        roles.append({
            'role': role,
            'record_range': [position, position + len(record)],
            'range': [body_start, body_end],
            'outer_range': [position, position + len(record)],
            'member_len': len(member),
        })
        parts.append(record)
        position += len(record)
    parts.append(b'Z 4\n')
    return b''.join(parts), roles


def build_conflict_tape():
    """Same tape with the member-2 slice bytes changed at overlap position."""
    m1 = z_member(b'F 0 0 0102030405\nF 1 0 aabb\n')
    bad = zlib.compress(b'F 0 0 01020304\n')[:-4]
    m2_conflict = z_member(b'F 0 3 ff05060708\n')
    m3 = z_member(b'F 2 0 0000000000000000\n')
    return b'KP1\n' + c_record(m1) + c_record(bad) + c_record(m2_conflict) + c_record(m3) + b'Z 4\n'


def random_blocks(data, seed, max_width=6):
    """Cut ``data`` into deterministic blocks of 1..max_width bytes."""
    rng = random.Random(seed)
    blocks = []
    pos = 0
    while pos < len(data):
        width = rng.randint(1, max_width)
        blocks.append(data[pos:pos + width])
        pos += width
    return blocks


def upload_blocks(db, tape, data, blocks):
    call(db,'open', tape=tape, model=MODEL)
    offset = 0
    for block in blocks:
        call(db,'append', tape=tape, offset=offset, block=block)
        offset += len(block)
    return call(db,'upload-status', tape=tape)


def evidence_signature(capture):
    return {
        'count': capture['count'],
        'pages': capture['pages'],
        'findings': capture['findings'],
        'quarantined': capture['quarantined'],
    }


def _fresh_db_path(db_path):
    if db_path is None:
        directory = Path(tempfile.mkdtemp(prefix='rackcache-c-verify-'))
        return str(directory / 'acceptance.db'), directory
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path), path.parent


def _resume_at_cuts(db_path, data, cuts):
    """Upload ``data`` stopping/reopening at every cut in ``cuts``."""
    with closing(app.connect(db_path)) as db:
        call(db,'open', tape='resume', model=MODEL)
        call(db,'append', tape='resume', offset=0, block=data[:cuts[0]])
    previous = cuts[0]
    for cut in cuts[1:]:
        with closing(app.connect(db_path)) as db:
            call(db,'append', tape='resume', offset=previous, block=data[previous:cut])
        previous = cut
    with closing(app.connect(db_path)) as db:
        call(db,'append', tape='resume', offset=previous, block=data[previous:])
        return call(db,'capture', tape='resume', capture='resume-seal')


def run_acceptance(db_path=None, chunk=5, seed=20261210):
    report = {'command': 'rackcache verify-c', 'model': MODEL, 'checks': [], 'outputs': {}}

    def step(name, detail=None, ok=True):
        entry = {'name': name, 'ok': ok}
        if detail is not None:
            entry['detail'] = detail
        report['checks'].append(entry)
        return entry

    actual_db, workdir = _fresh_db_path(db_path)
    report['db_path'] = actual_db
    report['workdir'] = str(workdir)

    tape, roles = build_main_tape()
    conflict_tape = build_conflict_tape()
    report['outputs']['main_tape_bytes'] = len(tape)
    report['outputs']['roles'] = roles

    db = app.connect(actual_db)
    try:
        # 1) Main tape via arbitrary seeded small chunks.
        blocks = random_blocks(tape, seed=seed, max_width=max(1, chunk))
        report['outputs']['main_chunk_count'] = len(blocks)
        status = upload_blocks(db, MAIN_TAPE, tape, blocks)
        check(status['phase'] == 'sealed', f'main tape not sealed: {status}')
        check(status['record_count'] == 4, f'Z must count 4 outer records, got {status["record_count"]}')
        check(status['quarantined_c_members'] == 1, 'expected one quarantined C')
        step('upload-random-small-chunks', {'chunks': len(blocks), 'offset': status['offset']})

        seal = call(db,'capture', tape=MAIN_TAPE, capture=MAIN_SEAL)
        report['outputs']['main_capture'] = seal
        check(seal['count'] == 4, 'main capture count must be 4')
        check(seal['pages'] == {'0': EXPECTED_PAGE0, '2': EXPECTED_PAGE2_ZERO},
              f'unexpected adopted pages: {seal["pages"]}')
        by_slot = {item['slot']: item for item in seal['findings']}
        check(by_slot[0]['status'] == 'adopted' and by_slot[0]['value'] == EXPECTED_PAGE0,
              'slot 0 must assemble across both members')
        check(by_slot[0]['ranges'] == [roles[0]['range'], roles[2]['range']],
              f'slot 0 provenance ranges wrong: {by_slot[0]["ranges"]}')
        check(by_slot[1]['status'] == 'incomplete' and by_slot[1]['value'] is None,
              'slot 1 has only a two-byte slice and must be incomplete')
        check(by_slot[1]['ranges'] == [roles[0]['range']], 'slot 1 must trace to member 1 range')
        check(by_slot[2]['status'] == 'adopted' and by_slot[2]['value'] == EXPECTED_PAGE2_ZERO,
              'real all-zero page must be adopted')
        check(by_slot[2]['ranges'] == [roles[3]['range']], 'slot 2 provenance range wrong')
        check(len(seal['quarantined']) == 1, 'exactly one quarantine expected')
        quarantine = seal['quarantined'][0]
        check(quarantine['range'] == roles[1]['range'],
              f'quarantine range {quarantine["range"]} != {roles[1]["range"]}')
        check(quarantine['outer_range'] == roles[1]['outer_range'], 'quarantine outer range mismatch')
        check('truncated' in quarantine['reason'], f'bad member reason unexpected: {quarantine["reason"]}')
        step('seal-assembles-pages-ranges-and-quarantine', {
            'pages': seal['pages'], 'quarantined': seal['quarantined'],
        })

        # 2) Whole / byte / random splits must yield identical sealed evidence.
        equivalents = {}
        whole = upload_blocks(db, 'c-whole', tape, [tape])
        equivalents['whole'] = evidence_signature(
            call(db,'capture', tape='c-whole', capture='seal-whole'))
        byte_blocks = [tape[i:i + 1] for i in range(len(tape))]
        upload_blocks(db, 'c-byte', tape, byte_blocks)
        equivalents['byte'] = evidence_signature(
            call(db,'capture', tape='c-byte', capture='seal-byte'))
        rand_tape_blocks = random_blocks(tape, seed=seed + 1, max_width=9)
        upload_blocks(db, 'c-rand', tape, rand_tape_blocks)
        equivalents['random'] = evidence_signature(
            call(db,'capture', tape='c-rand', capture='seal-rand'))
        baseline_sig = evidence_signature(seal)
        for mode, signature in equivalents.items():
            check(signature == baseline_sig, f'{mode} split sealed evidence differs')
        report['outputs']['split_equivalence'] = {
            'whole': {'chunks': 1},
            'byte': {'chunks': len(tape)},
            'random': {'chunks': len(rand_tape_blocks)},
        }
        step('whole-byte-random-seal-equivalent',
             {'modes': list(equivalents), 'finding_count': len(baseline_sig['findings'])})

        # 3) Reopen-resume stopped inside the length line / body / tail LF / after LF.
        resume_db = str(workdir / (Path(actual_db).stem + '-resume.db'))
        hdr_digit_cut = roles[0]['record_range'][0] + 3
        body_mid_cut = roles[0]['range'][0] + 4
        body_end_cut = roles[0]['range'][1]
        after_tail_cut = roles[0]['outer_range'][1]
        cuts = [hdr_digit_cut, body_mid_cut, body_end_cut, after_tail_cut]
        for cut in cuts:
            check(0 < cut < len(tape), f'resume cut {cut} out of range')
        resume_seal = _resume_at_cuts(resume_db, tape, cuts)
        check(evidence_signature(resume_seal) == baseline_sig,
              'reopen-resume across C framing stops changed sealed evidence')
        step('restart-resume-at-length-body-tail', {'cuts': cuts, 'resume_db': resume_db})

        # 4) Auto dispatch: one overlay artifact bound to the source tape.
        dispatch = call(db,'dispatch', capture=MAIN_SEAL, bundle=MAIN_BUNDLE)
        report['outputs']['dispatch'] = dispatch
        check(dispatch['dispatch_strategy'] == 'fragment-overlay-v1', 'unexpected strategy')
        check(dispatch['mode'] == 'overlay', 'C-tape strategy must be overlay')
        check(dispatch['dispatch_reused'] is False, 'first dispatch must create the artifact')
        check(dispatch['pages'] == {'0': EXPECTED_PAGE0, '2': EXPECTED_PAGE2_ZERO},
              'dispatch bundle pages wrong')
        check(dispatch['source']['tape'] == MAIN_TAPE and dispatch['source']['capture'] == MAIN_SEAL,
              'dispatch must bind original tape and evidence')
        check(dispatch['source']['ranges']['0'] == [roles[0]['range'], roles[2]['range']],
              'dispatch origin ranges for page 0 wrong')
        step('dispatch-creates-overlay', {'bundle': MAIN_BUNDLE, 'digest': dispatch['digest']})

        # Re-submit under a new capture name and a new bundle name: same artifact.
        call(db,'capture', tape=MAIN_TAPE, capture=MAIN_SEAL + '-alias')
        repeat = call(db,'dispatch', capture=MAIN_SEAL + '-alias', bundle='c-dispatch-alias')
        check(repeat['dispatch_reused'] is True, 'repeat dispatch must report reuse')
        check(repeat['bundle'] == MAIN_BUNDLE, 'rename must not create a second bundle')
        check(repeat['digest'] == dispatch['digest'], 'repeat artifact digest changed')
        try:
            call(db,'bundle', bundle='c-dispatch-alias')
            raise AcceptanceError('aliased bundle name must not exist')
        except ValueError as error:
            check('unknown bundle' in str(error), f'unexpected alias lookup error: {error}')
        binding = call(db,'dispatch-view', tape=MAIN_TAPE)
        check(binding['bundle'] == MAIN_BUNDLE and binding['capture'] == MAIN_SEAL,
              'dispatch binding must keep the first evidence name')
        step('dispatch-idempotent-per-tape', {'returned_bundle': repeat['bundle'], 'reused': True})

        # 5) Register the two target nodes.
        legacy = call(db,'node', node=LEGACY_NODE, model=MODEL, profile='legacy')
        modern = call(db,'node', node=MODERN_NODE, model=MODEL, profile='modern',
                          pages={'1': EXPECTED_PAGE1_WARM})
        report['outputs']['nodes'] = {'legacy': legacy, 'modern': modern}
        check(legacy['accepts'] == ['image'] and legacy['resident_pages'] == 0,
              'legacy node must be an empty image-only rack')
        check(modern['pages'] == {'1': EXPECTED_PAGE1_WARM}, 'modern warm page seeded wrong')
        step('register-legacy-empty-and-modern-warm', {
            'legacy': {'profile': 'legacy', 'pages': 0},
            'modern': {'profile': 'modern', 'pages': modern['pages']},
        })

        # 6) Install the SAME artifact to both nodes; legacy refusal is the result.
        legacy_result = {'attempted_ticket': LEGACY_TICKET, 'accepted': False}
        try:
            call(db,'install', ticket=LEGACY_TICKET, bundle=MAIN_BUNDLE, node=LEGACY_NODE)
            raise AcceptanceError('legacy install of an overlay artifact must be refused')
        except ValueError as error:
            legacy_result['error'] = str(error)
            check('does not support overlay' in str(error), f'wrong legacy refusal: {error}')
        legacy_resident = call(db,'resident', node=LEGACY_NODE)
        check(legacy_resident['revision'] == 0 and legacy_resident['pages'] == {},
              'refused legacy install must leave the rack pristine')
        report['outputs']['legacy_acceptance'] = legacy_result
        step('legacy-rejects-overlay-at-load', legacy_result)

        receipt = call(db,'install', ticket=MODERN_TICKET, bundle=MAIN_BUNDLE, node=MODERN_NODE)
        report['outputs']['modern_receipt'] = receipt
        check(receipt['mode'] == 'overlay', 'modern install mode must be overlay')
        check(receipt['installed'] == [0, 2], f'installed slots wrong: {receipt["installed"]}')
        check(receipt['retained'] == [1], f'warm page 1 must be retained: {receipt["retained"]}')
        check(receipt['after'] == 1, 'first install must move revision 0 -> 1')
        modern_resident = call(db,'resident', node=MODERN_NODE)
        check(modern_resident['pages'] == {
            '0': EXPECTED_PAGE0, '1': EXPECTED_PAGE1_WARM, '2': EXPECTED_PAGE2_ZERO},
            f'modern resident pages wrong: {modern_resident["pages"]}')
        step('modern-overlay-installs-and-retains-page1', {
            'receipt': {k: receipt[k] for k in ('ticket', 'mode', 'installed', 'retained', 'after')},
        })

        probe_main = call(db,'probe', job='proof-main', node=MODERN_NODE, slots=[0, 1, 2])
        report['outputs']['probe_main'] = probe_main
        values = {row['slot']: row['value'] for row in probe_main['reads']}
        check(values == {0: EXPECTED_PAGE0, 1: EXPECTED_PAGE1_WARM, 2: EXPECTED_PAGE2_ZERO},
              f'probe values wrong: {values}')
        scores = {row['slot']: row['score'] for row in probe_main['reads']}
        check(scores == {0: 36, 1: 1292, 2: 0}, f'probe scores wrong: {scores}')
        check(probe_main['complete'] is True and probe_main['combined_score'] == 1328,
              'combined probe score must be 1328')
        step('probe-reads-0-1-2-real-bytes', {'values': values, 'scores': scores,
                                              'combined_score': probe_main['combined_score']})

        # 7) Counterexample tape: same Z count, conflicting slot 0 undeliverable.
        conflict_status = upload_blocks(db, 'c-conflict', conflict_tape,
                                        random_blocks(conflict_tape, seed=seed + 2, max_width=4))
        check(conflict_status['record_count'] == 4, 'counterexample Z count must stay 4')
        conflict_seal = call(db,'capture', tape='c-conflict', capture='c-conflict-seal')
        report['outputs']['conflict_capture'] = conflict_seal
        check(conflict_seal['count'] == 4, 'counterexample record count changed')
        ce0 = call(db,'page-evidence', capture='c-conflict-seal', slot=0)
        check(ce0['status'] == 'conflict' and ce0['value'] is None,
              f'counterexample slot 0 must conflict: {ce0}')
        check(any(clash['offset'] == 3 and 'ff' in clash['values']
                  for clash in ce0.get('clashes', [])),
              f'conflict must be at page offset 3: {ce0.get("clashes")}')
        check('0' not in conflict_seal['pages'] and conflict_seal['pages'].get('2') == EXPECTED_PAGE2_ZERO,
              'conflicting page 0 must not be adopted')
        conflict_dispatch = call(db,'dispatch', capture='c-conflict-seal',
                                     bundle='c-conflict-dispatch')
        check(conflict_dispatch['pages'] == {'2': EXPECTED_PAGE2_ZERO},
              'counterexample dispatch must omit conflicted page 0')
        step('counterexample-keeps-count-but-page0-conflicts', {
            'count': conflict_seal['count'], 'slot0_status': ce0['status'],
            'clashes': ce0.get('clashes'), 'dispatch_pages': conflict_dispatch['pages'],
        })

        # 8) Evict page 0 and observe the probe miss.
        eviction = call(db,'evict', node=MODERN_NODE, slot=0)
        report['outputs']['evict_page0'] = eviction
        check(eviction['evicted'] is True and eviction['revision'] == 2, 'eviction result wrong')
        probe_missing = call(db,'probe', job='proof-after-evict', node=MODERN_NODE, slots=[0, 1, 2])
        miss_values = {row['slot']: (row['hit'], row['value']) for row in probe_missing['reads']}
        check(miss_values[0] == (False, None), 'page 0 must probe as a miss after eviction')
        check(miss_values[1] == (True, EXPECTED_PAGE1_WARM) and
              miss_values[2] == (True, EXPECTED_PAGE2_ZERO), 'pages 1/2 must survive eviction')
        check(probe_missing['complete'] is False and probe_missing['combined_score'] is None,
              'a missing page makes the combined score incomplete')
        step('evict-page0-probe-miss', {'probe': probe_missing})

        # 9) Restart the database process, then repair exactly page 0 by receipt.
        db.close()
        db = app.connect(actual_db)
        receipt_after_restart = call(db,'receipt', ticket=MODERN_TICKET)
        check(receipt_after_restart['ticket'] == MODERN_TICKET and
              receipt_after_restart['digest'] == receipt['digest'],
              'original install receipt must survive restart')
        repair = call(db,'repair', request=REPAIR_REQUEST, ticket=MODERN_TICKET, slot=0)
        report['outputs']['repair_page0'] = repair
        check(repair['applied'] is True and repair['value'] == EXPECTED_PAGE0,
              'repair must restore the exact receipt bytes')
        check(repair['node'] == MODERN_NODE and repair['revision'] == 3,
              f'repair must bind modern and move revision to 3: {repair}')
        # Same request replay in the same process: one effect only.
        repair_replay = call(db,'repair', request=REPAIR_REQUEST, ticket=MODERN_TICKET, slot=0)
        check(repair_replay == repair, 'identical repair request must replay the same record')
        resident_after_repair = call(db,'resident', node=MODERN_NODE)
        check(resident_after_repair['revision'] == 3, 'repair replay must not bump revision again')
        step('repair-page0-from-receipt', repair)

        # Restart again: repair record queryable and replay still idempotent.
        db.close()
        db = app.connect(actual_db)
        stored_repair = call(db,'repair-view', request=REPAIR_REQUEST)
        check(stored_repair == repair, 'repair record must survive restart')
        repair_replay_restart = call(db,'repair', request=REPAIR_REQUEST,
                                         ticket=MODERN_TICKET, slot=0)
        check(repair_replay_restart == repair, 'repair replay after restart must be idempotent')
        history = call(db,'repair-history', ticket=MODERN_TICKET)
        check(len(history['repairs']) == 1 and history['repairs'][0]['request'] == REPAIR_REQUEST,
              'exactly one durable repair record expected')
        step('repair-record-survives-restart', {'repair': stored_repair, 'history_count': 1})

        probe_repaired = call(db,'probe', job='proof-after-repair',
                                  node=MODERN_NODE, slots=[0, 1, 2])
        report['outputs']['probe_after_repair'] = probe_repaired
        repaired_values = {row['slot']: row['value'] for row in probe_repaired['reads']}
        check(repaired_values == {0: EXPECTED_PAGE0, 1: EXPECTED_PAGE1_WARM, 2: EXPECTED_PAGE2_ZERO},
              f'post-repair probe values wrong: {repaired_values}')
        repaired_scores = {row['slot']: row['score'] for row in probe_repaired['reads']}
        check(repaired_scores == {0: 36, 1: 1292, 2: 0}, 'post-repair scores wrong')
        step('probe-after-repair-reads-correct-bytes', {'values': repaired_values,
                                                         'combined': probe_repaired['combined_score']})

        # 10) Negative repairs must leave every actual state untouched.
        negatives = []

        def expect_refusal(name, **arguments):
            before = call(db,'resident', node=MODERN_NODE)
            legacy_before = call(db,'resident', node=LEGACY_NODE)
            try:
                call(db,'repair', **arguments)
                raise AcceptanceError(f'{name}: repair unexpectedly succeeded')
            except ValueError as error:
                after = call(db,'resident', node=MODERN_NODE)
                legacy_after = call(db,'resident', node=LEGACY_NODE)
                check(after == before, f'{name}: modern resident state changed')
                check(legacy_after == legacy_before, f'{name}: legacy resident state changed')
                negatives.append({'name': name, 'arguments': arguments, 'error': str(error)})
                return str(error)

        err_page1 = expect_refusal(
            'repair-undelivered-page1',
            request='repair-page1-try', ticket=MODERN_TICKET, slot=1)
        check('not written by receipt' in err_page1, f'page1 refusal reason wrong: {err_page1}')
        err_cross = expect_refusal(
            'repair-other-node',
            request='repair-cross-node', ticket=MODERN_TICKET, slot=0, node=LEGACY_NODE)
        check('bound to node' in err_cross, f'cross-node refusal reason wrong: {err_cross}')
        err_live = expect_refusal(
            'repair-live-page0',
            request='repair-page0-live-again', ticket=MODERN_TICKET, slot=0)
        check('still resident' in err_live, f'live-slot refusal reason wrong: {err_live}')
        report['outputs']['negative_repairs'] = negatives
        step('negative-repairs-change-nothing', {'refusals': [item['error'] for item in negatives]})

        # 11) Ordinary KP1 route (seal -> image pack -> legacy install) stays live.
        plain_tape = _plain_tape()
        upload_blocks(db, PLAIN_TAPE, plain_tape, [plain_tape[i:i + 3] for i in range(0, len(plain_tape), 3)])
        call(db,'capture', tape=PLAIN_TAPE, capture=PLAIN_SEAL)
        plain_bundle = call(db,'pack', bundle=PLAIN_BUNDLE, mode='image', capture=PLAIN_SEAL)
        check(plain_bundle['pages'] == {'0': EXPECTED_PAGE0, '2': EXPECTED_PAGE2_ZERO},
              'ordinary pack pages wrong')
        plain_receipt = call(db,'install', ticket=PLAIN_TICKET, bundle=PLAIN_BUNDLE, node=LEGACY_NODE)
        check(plain_receipt['mode'] == 'image' and plain_receipt['installed'] == [0, 2],
              'ordinary image install to legacy failed')
        legacy_probe = call(db,'probe', job='legacy-plain-proof', node=LEGACY_NODE, slots=[0, 2])
        legacy_values = {row['slot']: row['value'] for row in legacy_probe['reads']}
        check(legacy_values == {0: EXPECTED_PAGE0, 2: EXPECTED_PAGE2_ZERO},
              f'legacy ordinary probe wrong: {legacy_values}')
        report['outputs']['ordinary_route'] = {
            'receipt': plain_receipt, 'probe': legacy_probe,
        }
        step('ordinary-plain-route-still-works-on-legacy', {'probe_values': legacy_values})

        final_modern = call(db,'resident', node=MODERN_NODE)
        final_legacy = call(db,'resident', node=LEGACY_NODE)
        report['outputs']['final_resident'] = {'modern': final_modern, 'legacy': final_legacy}
        report['ok'] = True
        return report
    finally:
        db.close()


def _plain_tape():
    from .wire import service as wire
    return wire.encode([(0, EXPECTED_PAGE0), (2, EXPECTED_PAGE2_ZERO)])


def format_report(report):
    lines = []
    lines.append('rackcache compressed-KP1 acceptance verification')
    lines.append(f'database: {report["db_path"]}')
    for index, check_entry in enumerate(report['checks'], 1):
        mark = 'PASS' if check_entry['ok'] else 'FAIL'
        lines.append(f'[{mark}] {index:02d} {check_entry["name"]}')
    lines.append('')
    lines.append('Key reads:')
    probe = report['outputs'].get('probe_after_repair', {})
    for read in probe.get('reads', []):
        lines.append(f'  modern slot {read["slot"]}: hit={read["hit"]} value={read["value"]} score={read["score"]}')
    legacy = report['outputs'].get('ordinary_route', {}).get('probe', {})
    for read in legacy.get('reads', []):
        lines.append(f'  legacy  slot {read["slot"]}: hit={read["hit"]} value={read["value"]} score={read["score"]}')
    lines.append('')
    lines.append('All acceptance checks passed.')
    return '\n'.join(lines)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='Run the compressed KP1-C acceptance scenario')
    parser.add_argument('--db', default=None, help='SQLite path (default: fresh temp database)')
    parser.add_argument('--chunk', type=int, default=5, help='random upload max block width')
    parser.add_argument('--seed', type=int, default=20261210)
    parser.add_argument('--json', action='store_true', help='print the full JSON report')
    args = parser.parse_args(argv)
    report = run_acceptance(db_path=args.db, chunk=args.chunk, seed=args.seed)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(format_report(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
