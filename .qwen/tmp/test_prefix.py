"""Scratch-DB verification for board task prefixes. Uses a throwaway SQLite
file; the live instance/taskmaster.db is never touched."""
import os
import re
import sys

PROJECT = r"D:\Dev_4\1_taskmaster"
sys.path.insert(0, PROJECT)
os.chdir(PROJECT)

TEST_DB = os.path.join(PROJECT, "instance", "_test_prefix.db")
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

from flask import Flask
from models import db, Board, Task, User
from app import login_manager  # imported first: app.py wires boards/tasks without the cycle
from boards import board_view
from tasks import task_view, get_new_board_task_code

test_app = Flask(
    "taskmaster-prefix-test",
    template_folder=os.path.join(PROJECT, "templates"),
    static_folder=os.path.join(PROJECT, "static"),
)
test_app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + TEST_DB.replace("\\", "/")
test_app.config["SECRET_KEY"] = "test-secret"
test_app.config["WTF_CSRF_ENABLED"] = False
test_app.config["TESTING"] = True

db.init_app(test_app)
login_manager.init_app(test_app)
test_app.register_blueprint(board_view)
test_app.register_blueprint(task_view)


# base.html references app-level endpoints (kanban, login, logout, ...);
# stub them so templates render in this scratch app.
@test_app.route("/kanban/", endpoint="kanban")
def kanban_stub():
    return ""


@test_app.route("/", endpoint="index")
def index_stub():
    return ""


@test_app.route("/login/", methods=["GET", "POST"], endpoint="login")
def login_stub():
    return ""


@test_app.route("/logout", endpoint="logout")
def logout_stub():
    return ""


@test_app.route("/register/", methods=["GET", "POST"], endpoint="register")
def register_stub():
    return ""

failures = []


def check(name, cond, extra=""):
    status = "PASS" if cond else "FAIL"
    line = f"[{status}] {name}"
    if extra and not cond:
        line += f" -- {extra}"
    print(line)
    if not cond:
        failures.append(name)


with test_app.app_context():
    db.create_all()
    user = User(username="prefix_tester", email="pt@example.com")
    user.set_password("test-pass-123")
    db.session.add(user)
    db.session.commit()
    user_id = user.id

client = test_app.test_client()
with client.session_transaction() as sess:
    sess["_user_id"] = str(user_id)

# 1. board create page shows the prefix field
resp = client.get("/boards/create/")
check("board create page renders", resp.status_code == 200, resp.status_code)
check("board create page has prefix field", b"task prefix" in resp.data)

# 2. create board with prefix
resp = client.post("/boards/create/", data={"name": "prefix-test", "prefix": "PT"})
check("board create redirects", resp.status_code == 302, resp.status_code)
with test_app.app_context():
    board = Board.query.filter_by(name="prefix-test").one_or_none()
    check("board created with prefix PT", board is not None and board.prefix == "PT")
    board_id = board.id if board else None

# 3. task create page: board preselected from current_board + next-code hint
resp = client.get(f"/tasks/create/?current_board={board_id}")
html = resp.data.decode()
check("task create page renders", resp.status_code == 200, resp.status_code)
check(
    "current_board preselected in dropdown",
    re.search(rf'<option\b[^>]*\bselected\b[^>]*\bvalue="{board_id}"', html) is not None,
)
check("next-code hint data contains PT-1", '"PT-1"' in html)

# 4. first task on the board gets PT-1 (empty backlog path)
resp = client.post(
    "/tasks/create/",
    data={"name": "first task", "description": "d1", "board_id": str(board_id)},
)
check(
    "first task redirects to /tasks/PT-1/",
    resp.status_code == 302 and resp.headers.get("Location", "").endswith("/tasks/PT-1/"),
    f'{resp.status_code} {resp.headers.get("Location")}',
)
with test_app.app_context():
    t = Task.query.filter_by(code="PT-1").one_or_none()
    check("task PT-1 exists on the board", t is not None and t.board_id == board_id)

# 5. second task on the board gets PT-2
resp = client.post(
    "/tasks/create/",
    data={"name": "second task", "description": "d2", "board_id": str(board_id)},
)
with test_app.app_context():
    t2 = Task.query.filter_by(code="PT-2").one_or_none()
    check("task PT-2 exists", t2 is not None)

# 6. another board sharing the prefix skips globally-taken numbers
client.post("/boards/create/", data={"name": "prefix-test-2", "prefix": "PT"})
with test_app.app_context():
    board2 = Board.query.filter_by(name="prefix-test-2").one_or_none()
    check("second board created", board2 is not None)
    if board2:
        check(
            "same-prefix board next code is PT-3",
            get_new_board_task_code(board2) == "PT-3",
            get_new_board_task_code(board2),
        )

# 7. board without a prefix falls back to TM
with test_app.app_context():
    plain = Board(name="plain-board")
    check("prefix-less board falls back to TM", get_new_board_task_code(plain) == "TM-1")

# 8. editing a board updates its prefix
resp = client.post(f"/boards/{board_id}/edit/", data={"name": "prefix-test", "prefix": "PTX"})
with test_app.app_context():
    db.session.expire_all()
    edited = db.session.get(Board, board_id)
    check("board prefix updated on edit", edited.prefix == "PTX", edited.prefix)

# 9. pages that render board data still work
check("boards list renders", client.get("/boards/").status_code == 200)
check("board detail renders", client.get(f"/boards/{board_id}/").status_code == 200)
check("task detail renders", client.get("/tasks/PT-1/").status_code == 200)

# cleanup
try:
    os.remove(TEST_DB)
except OSError:
    pass

print()
if failures:
    print(f"FAILURES ({len(failures)}): {failures}")
    sys.exit(1)
print("ALL CHECKS PASSED")