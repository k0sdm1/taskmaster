import logging

import hashlib
import secrets
from datetime import datetime, timezone
from http import HTTPStatus
from http.client import HTTPException

from flask import Flask, redirect, request, flash, url_for, render_template, session, make_response, abort
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from decorators.user import admin_required
from forms.boards import BoardCreateForm
from forms.tasks import TaskCreateForm, TaskUpdateForm
from models import ApiToken, Board, Task, User, db
from forms.users import LoginForm, RegisterForm

from boards import board_view
from tasks import get_last_task, get_new_board_task_code, get_new_task_code, task_view

APP_NAME = "TaskMaster"

COLUMNS = [
    ('backlog', 'Buglog'),
    ('in-progress', 'In Progress'),
    ('review', 'Review'),
    ('done', 'Done'),
    ('holy-shit', 'Holy Shit!'),
]
COLUMN_STATUSES = [status for status, _ in COLUMNS]


logger = logging.getLogger(__name__)
logging.basicConfig(filename='taskmaster.log', encoding='utf-8', level=logging.DEBUG)


app = Flask(APP_NAME)
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///taskmaster.db"
app.config['SECRET_KEY'] = "88005553535"
db.init_app(app)

app.register_blueprint(board_view)
app.register_blueprint(task_view)

login_manager = LoginManager()
login_manager.init_app(app)


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


API_TOKEN_PREFIX = "tmk_"


def hash_api_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_api_token(user: User, name: str) -> tuple[str, ApiToken]:
    """Create an API token for a user. Returns the plaintext secret (shown once) and the stored token row."""
    secret = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
    api_token = ApiToken(
        user_id=user.id,
        name=name.strip() or "untitled",
        token_prefix=secret[:12],
        token_hash=hash_api_token(secret),
    )
    db.session.add(api_token)
    db.session.commit()
    return secret, api_token


@login_manager.unauthorized_handler
def unauthorized():
    # API clients expect JSON, browsers expect a redirect to the login page.
    if request.path.startswith("/api/"):
        return _api_error("authentication required", HTTPStatus.UNAUTHORIZED)
    return redirect(url_for("login", next=request.full_path))


@app.before_request
def authenticate_bearer_token():
    """Authenticate external API clients via 'Authorization: Bearer <token>'.

    Requests without a bearer header keep using session-cookie login (the web UI).
    A valid bearer token takes precedence over any session for this request.
    """
    if not request.path.startswith("/api/"):
        return

    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return

    token = header[len("Bearer "):].strip()
    api_token = ApiToken.query.filter_by(token_hash=hash_api_token(token)).first()
    if api_token is None:
        return _api_error("invalid or revoked API token", HTTPStatus.UNAUTHORIZED)

    user = db.session.get(User, api_token.user_id)
    if user is None:
        db.session.delete(api_token)
        db.session.commit()
        return _api_error("invalid or revoked API token", HTTPStatus.UNAUTHORIZED)

    login_user(user, force=True)
    api_token.last_used_at = datetime.now(timezone.utc)
    db.session.commit()

migrate = Migrate(app, db)

@app.route("/admin/")
@admin_required
def admin():
    users = User.query.order_by(User.username).all()
    return render_template("admin.html", users=users)

@app.route('/login/', methods=['GET', 'POST'])
def login():
    # Here we use a class of some kind to represent and validate our
    # client-side form data. For example, WTForms is a library that will
    # handle this for us, and we use a custom LoginForm to validate.
    form = LoginForm()
    if form.validate_on_submit():
        user: User = None
        try:
            user = User.query.filter(User.username == request.form.get("username")).first()
        except Exception as e:
            print(e)
            flash('User not found')

        if user is not None and user.check_password(password=request.form.get("password")):
            login_user(user)
            flash('Logged in successfully.', 'success')
            next = request.args.get('next')
            # url_has_allowed_host_and_scheme should check if the url is safe
            # for redirects, meaning it matches the request host.
            # See Django's url_has_allowed_host_and_scheme for an example.
            # if not url_has_allowed_host_and_scheme(next, request.host):
            #     return flask.abort(400)

            return redirect(next or url_for('kanban'))
    return render_template('login.html', form=form)


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Logged out", "success")
    return redirect(url_for("kanban"))


@app.route("/register/", methods=["GET", "POST"])
def register():
    form = RegisterForm()
    if form.validate_on_submit():
        username = request.form.get("username")
        password = request.form.get("password")
        email = request.form.get("email")

        user = User(
            username=username,
            email=email,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        return redirect(url_for("login"))

    return render_template("register.html", form=form)


@app.route("/test/")
def test_page():
    return redirect(url_for("index"))


def _sort_tasks(tasks):
    lookup = {t.code: t for t in tasks}

    # head = next(t for t in tasks if t.position_before is None)
    heads = [task for task in tasks if task.position_before is None]

    ordered = []
    visited = set()

    for head in heads:
        current: Task
        current = head
        while current:
            if current.code in visited:
                print(current.code, current.position_before, current.position_after)
                logger.debug(f"{current.code}, {current.position_before}, {current.position_after}")
                return tasks
                # raise Exception("Loop detected!")
            visited.add(current.code)
            ordered.append(current)
            current = lookup.get(current.position_after)

    # for t in ordered:
    #     print(t.code)
    if len(visited) != len(tasks):
        return tasks
    return ordered


def get_tasks(url_params: dict) -> list[Task]:
    query = (
        select(Task)
        .options(joinedload(Task.created_by), joinedload(Task.board))
        .order_by(Task.position)
    )
    board = url_params.get("board", None)
    if board is not None and board:
        print(board, type(board))
        query = query.where(Task.board_id == int(board))
    tasks = db.session.scalars(query).all()
    print(tasks)
    return tasks


def _set_task_new_position(task: Task, task_above: int | None, task_below: int | None):
    new_position = 0
    if task_above is not None and task_below is not None:
        # task placed between two tasks
        new_position = (int(task_above) + int(task_below)) // 2
    elif task_above is None and task_below is not None:
        # it is now first task, we substact from position below
        new_position = int(task_below) - 1_000_000
    elif task_below is None and task_above is not None:
        # it is now last task, we add to position above
        new_position = int(task_above) + 1_000_000
    else:
        # task is alone in the column
        new_position = 1_000_000

    print(f"{task.position=}, {new_position=}")
    task.position = new_position


def _api_error(message: str, status: int):
    return {"status": "error", "error": True, "message": message}, status


def _get_json_payload() -> dict | None:
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else None


def _task_payload(task: Task) -> dict:
    return {
        "id": task.id,
        "code": task.code,
        "name": task.name,
        "description": task.description,
        "status": task.status,
        "position": task.position,
        "board_id": task.board_id,
        "board": task.board.name if task.board else None,
        "created_by": task.created_by.username if task.created_by else None,
        "assigned_to": task.assigned_to.username if task.assigned_to else None,
    }


def _get_column_tasks(status: str, board_id: int | None, exclude_code: str | None = None) -> list[Task]:
    query = select(Task).where(Task.status == status).order_by(Task.position)
    if board_id is None:
        query = query.where(Task.board_id.is_(None))
    else:
        query = query.where(Task.board_id == board_id)
    tasks = db.session.scalars(query).all()
    if exclude_code is None:
        return tasks
    return [t for t in tasks if t.code != exclude_code]


def _resolve_placement(status: str, board_id: int | None, payload: dict, exclude_code: str | None = None):
    """Resolve the (above, below) neighbor tasks for placing a task inside a column.

    Accepts at most one of 'index', 'before_code', 'after_code'; defaults to the end of the column.
    Returns (above, below, error_message).
    """
    scope = _get_column_tasks(status, board_id, exclude_code=exclude_code)

    specified = [key for key in ("index", "before_code", "after_code") if payload.get(key) is not None]
    if len(specified) > 1:
        return None, None, "provide only one of 'index', 'before_code', 'after_code'"

    if "before_code" in specified or "after_code" in specified:
        code = payload.get("before_code") or payload.get("after_code")
        neighbor = Task.query.filter(Task.code == code).scalar()
        if neighbor is None:
            return None, None, f"task '{code}' not found"
        if neighbor not in scope:
            return None, None, f"task '{code}' is not in the target column"
        idx = scope.index(neighbor)
        if "after_code" in specified:
            idx += 1
    elif "index" in specified:
        index = payload["index"]
        if not isinstance(index, int) or isinstance(index, bool):
            return None, None, "'index' must be an integer"
        idx = max(0, min(index, len(scope)))
    else:
        idx = len(scope)

    above = scope[idx - 1] if idx > 0 else None
    below = scope[idx] if idx < len(scope) else None
    return above, below, None


def _apply_placement(task: Task, above: Task | None, below: Task | None):
    """Give a task its numeric position and keep the position_before/after linked list consistent."""
    _set_task_new_position(
        task=task,
        task_above=above.position if above is not None else None,
        task_below=below.position if below is not None else None,
    )

    # close the gap left by the task's old neighbors first, then link the new ones
    old_before_code, old_after_code = task.position_before, task.position_after
    old_before = Task.query.filter(Task.code == old_before_code).scalar() if old_before_code else None
    old_after = Task.query.filter(Task.code == old_after_code).scalar() if old_after_code else None
    if old_before is not None:
        old_before.position_after = old_after_code
    if old_after is not None:
        old_after.position_before = old_before_code

    task.position_before = above.code if above is not None else None
    task.position_after = below.code if below is not None else None
    if above is not None:
        above.position_after = task.code
    if below is not None:
        below.position_before = task.code


def _board_id_from_payload(payload: dict):
    """Validate the optional 'board_id' payload key.

    Returns (board_id, error_message). board_id is None when the key is absent or null.
    """
    if "board_id" not in payload or payload["board_id"] is None:
        return None, None
    board_id = payload["board_id"]
    if not isinstance(board_id, int) or isinstance(board_id, bool):
        return None, "'board_id' must be an integer or null"
    if db.session.get(Board, board_id) is None:
        return None, f"board {board_id} not found"
    return board_id, None


@app.route("/")
def index():
    # Landing page: what TaskMaster is and what it can do.
    return render_template("index.html")


@app.route("/kanban-legacy/")
def kanban_legacy():
    # Legacy board. The main board lives at /kanban/.
    print(request.args)
    context = {}
    tasks = get_tasks(request.args)
    # tasks = Task.query.all()
    boards = Board.query.all()
    current_board = request.args.get("board")
    context["current_board"] = int(current_board) if current_board is not None else ""
    print(current_board)
    # for task in tasks:
    #     print(task, task.position_before, task.position_after)
    # context["tasks"] = _sort_tasks(tasks)
    context["tasks"] = tasks
    context["columns"] = COLUMNS
    context["boards"] = boards
    # user_tasks = Task.query.filter(User.id==1).all()
    # print(user_tasks)

    response = make_response(render_template("kanban_legacy.html", context=context))

    return response


@app.route("/kanban/")
def kanban():
    # Main board
    context = {}
    tasks = get_tasks(request.args)
    only_mine = request.args.get("mine") == "1" and current_user.is_authenticated
    if only_mine:
        tasks = [task for task in tasks if task.assigned_to_id == current_user.id]
    context["only_mine"] = only_mine
    boards = Board.query.all()
    current_board = request.args.get("board")
    context["current_board"] = int(current_board) if current_board is not None else ""
    context["tasks"] = tasks
    context["columns"] = COLUMNS
    context["boards"] = boards
    return render_template("kanban.html", context=context)


@app.route("/kanban-s/")
def kanban_sortable():
    context = {}
    tasks = list(Task.query.all())
    for task in tasks:
        print(task, task.position_before, task.position_after)
    context["tasks"] = tasks
    context["columns"] = [('backlog', 'Buglog'), ('in-progress', 'In Progress'), ('review', 'Review'), ('done', 'Done'), ('holy-shit', 'Holy Shit!')]
    # user_tasks = Task.query.filter(User.id==1).all()
    # print(user_tasks)
    return render_template("kanban-sortable.html", context=context)


API_V1_DOCUMENT = {
    "name": "TaskMaster API",
    "version": "1",
    "description": (
        "REST API for TaskMaster, a kanban task board. Create boards and tasks, "
        "move tasks between columns, positions and boards. All endpoints live under "
        "/api/v1/ and exchange JSON."
    ),
    "authentication": {
        "scheme": "bearer token in the 'Authorization' header",
        "header_format": "Authorization: Bearer <token>",
        "obtain_token": (
            "Log in to the web UI and create a personal token at /tokens/ "
            "(the secret is shown exactly once). Admins can create tokens for any "
            "user via the admin panel or POST /api/v1/admin/tokens/create/."
        ),
        "notes": (
            "A token acts as its owning user. 'auth': 'user' means any valid token; "
            "'admin' means a token owned by an admin user; 'none' means no authentication. "
            "Invalid or revoked tokens are rejected with 401."
        ),
    },
    "task_statuses": COLUMN_STATUSES,
    "placement": {
        "description": (
            "Where a task goes inside its column. Provide at most one of the keys "
            "below; omit all of them to place the task at the end of the column."
        ),
        "keys": {
            "index": "integer, 0 = first position in the column",
            "before_code": "code of the task the new position goes before",
            "after_code": "code of the task the new position goes after",
        },
    },
    "error_format": {
        "shape": {"status": "error", "error": True, "message": "<reason>"},
        "note": "Non-2xx responses use this JSON shape.",
    },
    "typical_agent_workflow": [
        "POST /api/v1/tasks/create/ with status 'backlog' (or another column) to open a task",
        "POST /api/v1/tasks/move/ with status 'in-progress' when the job starts",
        "POST /api/v1/tasks/move/ with status 'done' when the job finishes",
    ],
    "endpoints": [
        {
            "name": "api_index",
            "method": "GET",
            "path": "/api/v1/",
            "auth": "none",
            "description": "This document. Open endpoint describing everything the API can do.",
        },
        {
            "name": "api_check_username_exist",
            "method": "GET",
            "path": "/api/v1/users/login/check-exist/",
            "auth": "none",
            "description": "Check whether a username is already taken.",
            "parameters": [
                {"name": "username", "in": "query", "type": "string", "required": True},
            ],
            "returns": {"user_exists": "boolean"},
        },
        {
            "name": "api_create_task",
            "method": "POST",
            "path": "/api/v1/tasks/create/",
            "auth": "user",
            "description": "Create a task. The task code is generated automatically (board prefix or 'TM').",
            "parameters": [
                {"name": "name", "in": "body", "type": "string", "required": True},
                {"name": "description", "in": "body", "type": "string", "required": False},
                {
                    "name": "status",
                    "in": "body",
                    "type": "string",
                    "required": False,
                    "default": "backlog",
                    "description": "one of task_statuses",
                },
                {"name": "board_id", "in": "body", "type": "int|null", "required": False},
            ],
            "placement_keys_supported": True,
            "returns": {"task": "task object with code, name, description, status, position, board, created_by, assigned_to"},
        },
        {
            "name": "api_create_board",
            "method": "POST",
            "path": "/api/v1/boards/create/",
            "auth": "user",
            "description": "Create a board. Task codes on the board get '<prefix>-<n>' codes (prefix defaults to 'TM').",
            "parameters": [
                {"name": "name", "in": "body", "type": "string", "required": True},
                {"name": "prefix", "in": "body", "type": "string", "required": False},
            ],
            "returns": {"board": {"id": "int", "name": "string", "prefix": "string|null"}},
        },
        {
            "name": "api_move_task",
            "method": "POST",
            "path": "/api/v1/tasks/move/",
            "auth": "user",
            "description": (
                "Move an existing task: change its column (status), board, and/or position. "
                "This is the endpoint for progressing tasks through the workflow."
            ),
            "parameters": [
                {"name": "code", "in": "body", "type": "string", "required": True, "description": "task code, e.g. 'TM-12'"},
                {"name": "status", "in": "body", "type": "string", "required": False, "description": "one of task_statuses"},
                {"name": "board_id", "in": "body", "type": "int|null", "required": False},
            ],
            "placement_keys_supported": True,
            "returns": {"task": "task object"},
        },
        {
            "name": "api_place_task",
            "method": "POST",
            "path": "/api/v1/tasks/place/",
            "auth": "user",
            "description": "Reorder an existing task within its current column without changing status or board.",
            "parameters": [
                {"name": "code", "in": "body", "type": "string", "required": True},
            ],
            "placement_keys_supported": True,
            "returns": {"task": "task object"},
        },
        {
            "name": "api_update_task",
            "method": "POST",
            "path": "/api/v1/tasks/update/",
            "auth": "user",
            "description": (
                "Legacy endpoint used by the web UI drag-and-drop; it expects raw neighbour "
                "codes and positions. API clients should use /api/v1/tasks/move/ instead."
            ),
            "parameters": [
                {"name": "code", "in": "body", "type": "string", "required": True},
                {"name": "previous_task_position", "in": "body", "type": "int", "required": False},
                {"name": "next_task_position", "in": "body", "type": "int", "required": False},
                {"name": "dragged_prev_task_code", "in": "body", "type": "string", "required": False},
                {"name": "dragged_next_task_code", "in": "body", "type": "string", "required": False},
                {"name": "new_previous_task_code", "in": "body", "type": "string", "required": False},
                {"name": "new_next_task_code", "in": "body", "type": "string", "required": False},
            ],
            "returns": {"status": "'ok' on success"},
        },
        {
            "name": "api_list_tokens",
            "method": "GET",
            "path": "/api/v1/admin/tokens/",
            "auth": "admin",
            "description": "List all API tokens (metadata only, never the secrets).",
            "returns": {"tokens": "array of token metadata"},
        },
        {
            "name": "api_create_token_for_user",
            "method": "POST",
            "path": "/api/v1/admin/tokens/create/",
            "auth": "admin",
            "description": "Create an API token for a user. The plaintext secret is returned once and never stored.",
            "parameters": [
                {"name": "user_id", "in": "body", "type": "int", "required": True},
                {"name": "name", "in": "body", "type": "string", "required": True},
            ],
            "returns": {"token": "plaintext secret (shown once)", "token_id": "int"},
        },
        {
            "name": "api_revoke_token",
            "method": "POST",
            "path": "/api/v1/admin/tokens/<token_id>/revoke/",
            "auth": "admin",
            "description": "Revoke an API token by id.",
            "parameters": [
                {"name": "token_id", "in": "path", "type": "int", "required": True},
            ],
            "returns": {"status": "'ok' on success"},
        },
        {
            "name": "update_server",
            "method": "GET",
            "path": "/api/v1/server-update/",
            "auth": "admin",
            "description": (
                "Compare the running code with origin/main (GitHub remotes only). If an update "
                "is available, flags it and the server restarts onto the new code."
            ),
            "returns": {"update_available": "boolean"},
        },
        {
            "name": "rebalance_tasks",
            "method": "GET",
            "path": "/api/v1/tasks/rebalance/",
            "auth": "admin",
            "description": "Rewrite all task positions to tidy per-column integers. Maintenance endpoint.",
            "returns": {"all": "tasks grouped by status"},
        },
    ],
}


@app.route("/api/v1/", methods=["GET"])
def api_index():
    """Open endpoint: tells API clients (assistant systems) what the API can do."""
    info = dict(API_V1_DOCUMENT)
    info["server"] = request.host_url
    return info, HTTPStatus.OK


@app.route("/api/v1/users/login/check-exist/", methods=["GET"])
def api_check_username_exist():
    username = request.args.get('username')
    user = User.query.filter(User.username == username).first()
    return {"user_exists": user is not None}

@app.route("/api/v1/tasks/update/", methods=["POST"])
@login_required
def api_update_task():
    payload = request.get_json()
    # print(payload)
    task = None
    if "code" in payload:
        task = Task.query.filter(Task.code==payload["code"]).scalar()
    if not task or task is None:
        return {"status": "error", "error": True, "message": "task not found"}, HTTPStatus.NOT_FOUND
    
    _set_task_new_position(
        task=task,
        task_above=payload.get("previous_task_position"),
        task_below=payload.get("next_task_position"),
    )

    if "status" in payload:
        task.status = payload["status"]

    drag_prev_task = Task.query.filter(Task.code==payload["dragged_prev_task_code"]).scalar()
    if drag_prev_task:
        drag_prev_task.position_after = payload["dragged_next_task_code"]
        db.session.add(drag_prev_task)
    
    drag_next_task = Task.query.filter(Task.code==payload["dragged_next_task_code"]).scalar()
    if drag_next_task:
        drag_next_task.position_before = payload["dragged_prev_task_code"]
        db.session.add(drag_next_task)

    task.position_after = payload["new_next_task_code"]
    task.position_before = payload["new_previous_task_code"]

    task_before = Task.query.filter(Task.code==payload["new_previous_task_code"]).scalar()
    if task_before:
        task_before.position_after = task.code
        db.session.add(task_before)
    task_after = Task.query.filter(Task.code==payload["new_next_task_code"]).scalar()
    if task_after:
        task_after.position_before = task.code
        db.session.add(task_after)

    db.session.commit()
    return {"status": "ok", "error": False, "message": "object successfully updated"}, HTTPStatus.OK
    # if db.session.is_modified(task):
    #     db.session.commit()
    #     return {"status": "ok", "error": False, "message": "object successfully updated"}, HTTPStatus.OK
    # return {"status": "ok", "error": False, "message": "no change"}, HTTPStatus.NOT_MODIFIED


@app.route("/api/v1/tasks/create/", methods=["POST"])
@login_required
def api_create_task():
    payload = _get_json_payload()
    if payload is None:
        return _api_error("request body must be a JSON object", HTTPStatus.BAD_REQUEST)

    name = str(payload.get("name") or "").strip()
    if not name:
        return _api_error("'name' is required", HTTPStatus.BAD_REQUEST)

    status = payload.get("status") or "backlog"
    if status not in COLUMN_STATUSES:
        return _api_error(
            f"invalid status '{status}'; expected one of: {', '.join(COLUMN_STATUSES)}",
            HTTPStatus.BAD_REQUEST,
        )

    board_id, error = _board_id_from_payload(payload)
    if error:
        return _api_error(error, HTTPStatus.NOT_FOUND if "not found" in error else HTTPStatus.BAD_REQUEST)

    above, below, error = _resolve_placement(status, board_id, payload)
    if error:
        return _api_error(error, HTTPStatus.BAD_REQUEST)

    last_task = get_last_task()
    board = db.session.get(Board, board_id) if board_id is not None else None
    new_task = Task(
        code=get_new_board_task_code(board) if board is not None else get_new_task_code(last_task=last_task),
        name=name,
        description=str(payload.get("description") or "").strip() or None,
        status=status,
        created_by_id=current_user.get_id(),
        board_id=board_id,
    )
    _set_task_new_position(
        task=new_task,
        task_above=above.position if above is not None else None,
        task_below=below.position if below is not None else None,
    )
    if above is not None:
        above.position_after = new_task.code
    if below is not None:
        below.position_before = new_task.code
    new_task.position_before = above.code if above is not None else None
    new_task.position_after = below.code if below is not None else None

    db.session.add(new_task)
    db.session.commit()
    return {
        "status": "ok",
        "error": False,
        "message": f"task {new_task.code} created",
        "task": _task_payload(new_task),
    }, HTTPStatus.CREATED


@app.route("/api/v1/boards/create/", methods=["POST"])
@login_required
def api_create_board():
    payload = _get_json_payload()
    if payload is None:
        return _api_error("request body must be a JSON object", HTTPStatus.BAD_REQUEST)

    name = str(payload.get("name") or "").strip()
    if not name:
        return _api_error("'name' is required", HTTPStatus.BAD_REQUEST)
    if Board.query.filter_by(name=name).first() is not None:
        return _api_error(f"board '{name}' already exists", HTTPStatus.CONFLICT)

    prefix = str(payload.get("prefix") or "").strip() or None
    new_board = Board(name=name, prefix=prefix)
    db.session.add(new_board)
    db.session.commit()
    return {
        "status": "ok",
        "error": False,
        "message": f"board '{new_board.name}' created",
        "board": {"id": new_board.id, "name": new_board.name, "prefix": new_board.prefix},
    }, HTTPStatus.CREATED


@app.route("/api/v1/tasks/move/", methods=["POST"])
@login_required
def api_move_task():
    payload = _get_json_payload()
    if payload is None:
        return _api_error("request body must be a JSON object", HTTPStatus.BAD_REQUEST)

    code = payload.get("code")
    if not code:
        return _api_error("'code' is required", HTTPStatus.BAD_REQUEST)
    task = Task.query.filter(Task.code == code).scalar()
    if task is None:
        return _api_error(f"task '{code}' not found", HTTPStatus.NOT_FOUND)

    if payload.get("status") is not None:
        status = payload["status"]
        if status not in COLUMN_STATUSES:
            return _api_error(
                f"invalid status '{status}'; expected one of: {', '.join(COLUMN_STATUSES)}",
                HTTPStatus.BAD_REQUEST,
            )
        task.status = status

    board_id = task.board_id
    if "board_id" in payload:
        board_id, error = _board_id_from_payload(payload)
        if error:
            return _api_error(error, HTTPStatus.NOT_FOUND if "not found" in error else HTTPStatus.BAD_REQUEST)
        task.board_id = board_id

    above, below, error = _resolve_placement(task.status, task.board_id, payload, exclude_code=task.code)
    if error:
        return _api_error(error, HTTPStatus.BAD_REQUEST)

    _apply_placement(task, above, below)
    db.session.commit()
    return {
        "status": "ok",
        "error": False,
        "message": f"task {task.code} moved",
        "task": _task_payload(task),
    }, HTTPStatus.OK


@app.route("/api/v1/tasks/place/", methods=["POST"])
@login_required
def api_place_task():
    payload = _get_json_payload()
    if payload is None:
        return _api_error("request body must be a JSON object", HTTPStatus.BAD_REQUEST)

    code = payload.get("code")
    if not code:
        return _api_error("'code' is required", HTTPStatus.BAD_REQUEST)
    task = Task.query.filter(Task.code == code).scalar()
    if task is None:
        return _api_error(f"task '{code}' not found", HTTPStatus.NOT_FOUND)

    above, below, error = _resolve_placement(task.status, task.board_id, payload, exclude_code=task.code)
    if error:
        return _api_error(error, HTTPStatus.BAD_REQUEST)

    _apply_placement(task, above, below)
    db.session.commit()
    return {
        "status": "ok",
        "error": False,
        "message": f"task {task.code} placed",
        "task": _task_payload(task),
    }, HTTPStatus.OK


@app.route("/tokens/")
@login_required
def tokens_page():
    tokens = (
        ApiToken.query.filter_by(user_id=current_user.id)
        .order_by(ApiToken.created_at.desc())
        .all()
    )
    new_token = session.pop("new_api_token", None)
    return render_template("tokens.html", tokens=tokens, new_token=new_token)


@app.route("/tokens/create/", methods=["POST"])
@login_required
def create_own_api_token():
    name = str(request.form.get("name") or "").strip()
    if not name:
        flash("Token name is required", "error")
        return redirect(url_for("tokens_page"))

    secret, _ = generate_api_token(current_user, name)
    # show the secret exactly once on the next page load
    session["new_api_token"] = secret
    return redirect(url_for("tokens_page"))


@app.route("/tokens/revoke/<int:token_id>/", methods=["POST"])
@login_required
def revoke_own_api_token(token_id):
    api_token = db.session.get(ApiToken, token_id)
    if api_token is None or api_token.user_id != current_user.id:
        abort(HTTPStatus.NOT_FOUND)
    db.session.delete(api_token)
    db.session.commit()
    flash("API token revoked", "success")
    return redirect(url_for("tokens_page"))


def _api_token_payload(api_token: ApiToken) -> dict:
    return {
        "id": api_token.id,
        "name": api_token.name,
        "token_prefix": api_token.token_prefix,
        "user": api_token.user.username if api_token.user else None,
        "created_at": api_token.created_at.isoformat() if api_token.created_at else None,
        "last_used_at": api_token.last_used_at.isoformat() if api_token.last_used_at else None,
    }


@app.route("/api/v1/admin/tokens/", methods=["GET"])
@admin_required
def api_list_tokens():
    tokens = ApiToken.query.order_by(ApiToken.created_at.desc()).all()
    return {"status": "ok", "error": False, "tokens": [_api_token_payload(t) for t in tokens]}, HTTPStatus.OK


@app.route("/api/v1/admin/tokens/create/", methods=["POST"])
@admin_required
def api_create_token_for_user():
    payload = _get_json_payload()
    if payload is None:
        return _api_error("request body must be a JSON object", HTTPStatus.BAD_REQUEST)

    user_id = payload.get("user_id")
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return _api_error("'user_id' is required and must be an integer", HTTPStatus.BAD_REQUEST)
    user = db.session.get(User, user_id)
    if user is None:
        return _api_error(f"user {user_id} not found", HTTPStatus.NOT_FOUND)

    name = str(payload.get("name") or "").strip()
    if not name:
        return _api_error("'name' is required", HTTPStatus.BAD_REQUEST)

    secret, api_token = generate_api_token(user, name)
    return {
        "status": "ok",
        "error": False,
        "message": f"API token for user '{user.username}' created; copy it now, it is not stored in plaintext",
        "token": secret,
        "token_id": api_token.id,
    }, HTTPStatus.CREATED


@app.route("/api/v1/admin/tokens/<int:token_id>/revoke/", methods=["POST"])
@admin_required
def api_revoke_token(token_id):
    api_token = db.session.get(ApiToken, token_id)
    if api_token is None:
        return _api_error(f"token {token_id} not found", HTTPStatus.NOT_FOUND)
    db.session.delete(api_token)
    db.session.commit()
    return {"status": "ok", "error": False, "message": f"token {token_id} revoked"}, HTTPStatus.OK


@app.route("/api/v1/server-update/")
@admin_required
def update_server():
    import subprocess
    from pathlib import Path

    remote_v = subprocess.check_output(
        ["git", "remote", "-v"]
    ).decode("utf-8")
    if not "https://github.com" in remote_v:
        return {
            "status": "ok",
            "errors": False,
            "update_available": False,
            "message": "update avaliable only with github https. manual check/update required."
        }, 200

    print("update checking")

    # Update remote refs
    subprocess.run(
        ["git", "fetch"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    print("fetch finishes")

    local = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        text=True
    ).strip()

    print("rev-parse HEAD finished")

    remote = subprocess.check_output(
        ["git", "rev-parse", "origin/main"],
        text=True
    ).strip()

    print("rev-parse origin/main finished")

    if local == remote:
        return {
            "status": "ok",
            "errors": False,
            "update_available": False,
            "message": "Server is already up to date."
        }, 200

    Path("update.flag").touch()

    return {
        "status": "ok",
        "errors": False,
        "update_available": True,
        "message": "Update found. Server will restart shortly."
    }, 200


@app.route("/api/v1/tasks/rebalance/")
@admin_required
def rebalance_tasks():
    all_statuses = db.session.scalars(select(Task.status).order_by(Task.status).distinct()).all()
    tasks = {}
    for status in all_statuses:
        qs = select(Task).where(Task.status == status).order_by(Task.position)
        tasks_in_status = db.session.scalars(qs).all()

        for idx, task in enumerate(tasks_in_status, start=1):
            task.position = idx * 1000000

        tasks[status] = [{"id": task.id, "name": task.name, "code": task.code, "position": task.position} for task in tasks_in_status]
    print(tasks)
    db.session.commit()
    return {"all": tasks}, 200


@app.errorhandler(404)
def page_not_found(e):
    if request.path.startswith("/api/"):
        return _api_error("not found", HTTPStatus.NOT_FOUND)
    return render_template("404.html"), 404
