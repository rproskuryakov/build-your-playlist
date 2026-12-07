from app import db


class FakeConn:
    def __init__(self):
        self.executed, self.committed = [], False

    def execute(self, sql):
        self.executed.append(sql)

    def commit(self):
        self.committed = True


def test_configure_turns_jit_off_and_leaves_the_connection_idle(monkeypatch):
    registered = []
    monkeypatch.setattr(db, "register_vector", registered.append)
    conn = FakeConn()
    db.configure(conn)
    assert registered == [conn] and conn.executed == ["SET jit = off"] and conn.committed
