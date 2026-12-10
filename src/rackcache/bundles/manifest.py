"""Build and verify a byte-stable image or overlay manifest."""
import hashlib
import json
import re

from .contracts import Bundle, page_map, transfer_mode

FORMAT_REVISION = 1
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')


def dump(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def build(model, mode, pages, source):
    mode = transfer_mode(mode)
    pages = page_map(pages)
    if not pages:
        raise ValueError('cannot dispatch without at least one verified page')
    payload = {
        'format': FORMAT_REVISION,
        'model': model,
        'mode': mode,
        'pages': pages,
        'source': source,
    }
    encoded = dump(payload)
    return encoded, digest_of(encoded)


def digest_of(encoded):
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def read(name, payload, digest):
    if digest_of(payload) != digest:
        raise ValueError('bundle failed its persisted integrity check')
    artifact = json.loads(payload)
    if artifact['format'] != FORMAT_REVISION:
        raise ValueError('unsupported manifest format')
    pages = page_map(artifact['pages'])
    return Bundle(name, artifact['model'], transfer_mode(artifact['mode']), pages, artifact['source'], digest)


def describe_changes(current, bundle):
    """Compare the actual resident pages to a complete transfer result."""
    after = dict(bundle.pages) if bundle.mode == 'image' else current | bundle.pages
    installed = sorted(map(int, bundle.pages))
    removed = sorted(map(int, current.keys() - after.keys()))
    retained = sorted(map(int, after.keys() - bundle.pages.keys()))
    changed = sorted(int(slot) for slot, value in after.items() if current.get(slot) != value)
    return after, {'installed': installed, 'removed': removed, 'retained': retained, 'changed': changed}


def verify_transfer(name, payload, digest):
    if not isinstance(payload, str) or len(payload) > MAX_MANIFEST_BYTES:
        raise ValueError('transport manifest must be a sized JSON string')
    if not isinstance(digest, str) or len(digest) != 64 or digest_of(payload) != digest:
        raise ValueError('transport manifest digest mismatch')
    data = json.loads(payload)
    if not isinstance(data, dict) or data.keys() != {'format', 'model', 'mode', 'pages', 'source'}:
        raise ValueError('transport manifest has invalid fields')
    model, source = data['model'], data['source']
    if not isinstance(model, str) or _MODEL.fullmatch(model) is None:
        raise ValueError('transport manifest has invalid model')
    if source is not None:
        check_origin(source, data['pages'])
    if build(model, data['mode'], data['pages'], source) != (payload, digest):
        raise ValueError('transport manifest is not in canonical form')
    return read(name, payload, digest)



def check_origin(source, pages):
    if not isinstance(source, dict) or source.keys() != {'tape', 'capture', 'digest', 'ranges'}:
        raise ValueError('transport origin has invalid fields')
    for identifier in ('tape', 'capture'):
        value = source[identifier]
        if not isinstance(value, str) or _MODEL.fullmatch(value) is None:
            raise ValueError('transport origin has an invalid identifier')
    if not isinstance(source['digest'], str) or re.fullmatch(r'[0-9a-f]{64}', source['digest']) is None:
        raise ValueError('transport origin has an invalid digest')
    ranges = source['ranges']
    if not isinstance(ranges, dict) or ranges.keys() != page_map(pages).keys():
        raise ValueError('transport origin does not cover all dispatched pages')
    for spans in ranges.values():
        if not isinstance(spans, list) or not spans:
            raise ValueError('transport origin has no ranges for a page')
        for span in spans:
            if (not isinstance(span, list) or len(span) != 2
                    or any(type(offset) is not int for offset in span) or not 0 <= span[0] < span[1]):
                raise ValueError('transport origin has an invalid byte range')
