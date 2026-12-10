from contextlib import closing
import unittest

from rackcache import app
from rackcache.wire import service as wire


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.db = app.connect(':memory:')
        self.addCleanup(self.db.close)

    def command(self, operation, **arguments):
        return app.call(self.db, operation, arguments)

    def tape(self, name, pages, model='sparrow'):
        self.command('open', tape=name, model=model)
        self.command('append', tape=name, offset=0, block=wire.encode(pages))

    def manufacture(self, mode='image', bundle='dispatch', model='sparrow', pages=None):
        if pages is None:
            pages = {'0': '0102030405060708', '2': '0000000000000000'}
        return self.command('pack', bundle=bundle, mode=mode, model=model, pages=pages)

    def node(self, name='rack-a', model='sparrow', profile='modern', pages=None):
        return self.command('node', node=name, model=model, profile=profile, pages=pages)

    def install(self, ticket='load-1', bundle='dispatch', node='rack-a'):
        return self.command('install', ticket=ticket, bundle=bundle, node=node)

    def probe(self, job, slots, node='rack-a', query=None):
        return self.command('probe', job=job, node=node, slots=slots, query=query)


def external(path, operation, **arguments):
    with closing(app.connect(path)) as db:
        return app.call(db, operation, arguments)
