import threading

from django.conf import settings
from neo4j import READ_ACCESS, WRITE_ACCESS, GraphDatabase
from neo4j.exceptions import AuthError, Neo4jError, ServiceUnavailable, SessionExpired


class GraphError(RuntimeError):
    pass


class GraphUnavailable(GraphError):
    pass


class GraphQueryError(GraphError):
    pass


class Neo4jStore:
    def __init__(self, uri, username, password, database="neo4j"):
        self.database = database
        self._driver = GraphDatabase.driver(uri, auth=(username, password), connection_timeout=10)

    def _run(self, query, params, write):
        def work(tx):
            return [record.data() for record in tx.run(query, params)]

        try:
            with self._driver.session(database=self.database,
                                      default_access_mode=WRITE_ACCESS if write else READ_ACCESS) as session:
                return session.execute_write(work) if write else session.execute_read(work)
        # AuthError is itself a Neo4jError, so it has to be caught first
        except (ServiceUnavailable, SessionExpired, AuthError, OSError) as exc:
            raise GraphUnavailable(str(exc)) from exc
        except Neo4jError as exc:
            raise GraphQueryError(f"{exc.code}: {exc.message}" if exc.code else str(exc)) from exc

    def read(self, query, **params):
        return self._run(query, params, write=False)

    def write(self, query, **params):
        return self._run(query, params, write=True)


_store = None
_lock = threading.Lock()


def get_graph():
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                cfg = settings.NEO4J
                _store = Neo4jStore(cfg["URI"], cfg["USERNAME"], cfg["PASSWORD"], cfg["DATABASE"])
    return _store


def set_graph(store):
    # tests swap in an in-memory store
    global _store
    _store = store
