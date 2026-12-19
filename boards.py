from app import db
from forms.boards import BoardCreateForm, BoardEditForm
from models import Board, Task, User
from sqlalchemy import func, select
from flask import Blueprint, flash, make_response, redirect, render_template, request, url_for

board_view = Blueprint('board_view', __name__)

BOARDS_PER_PAGE = 12
TASKS_PER_PAGE = 20


@board_view.route("/boards/")
def boards():
    page = request.args.get("page", 1, type=int)
    pages = max(1, -(-Board.query.count() // BOARDS_PER_PAGE))
    page = min(max(page, 1), pages)

    pagination = Board.query.order_by(Board.id).paginate(
        page=page, per_page=BOARDS_PER_PAGE, error_out=False
    )

    # one aggregate query for task counts of every board
    counts = dict(
        db.session.execute(
            select(Board.id, func.count(Task.id))
            .outerjoin(Task, Task.board_id == Board.id)
            .group_by(Board.id)
        ).all()
    )
    task_counts = {board.id: counts.get(board.id, 0) for board in pagination.items}

    response = make_response(
        render_template(
            "boards_list.html",
            boards=pagination.items,
            task_counts=task_counts,
            pagination=pagination,
        )
    )

    return response


@board_view.route("/boards/<int:board_id>/")
def board_detail(board_id):
    board = Board.query.get_or_404(board_id)

    q = request.args.get("q", "").strip()
    user_id = request.args.get("user", type=int)
    sort = "desc" if request.args.get("sort") == "desc" else "asc"

    # users involved in this board (as creator or assignee) for the filter dropdown
    involved_ids = set(
        db.session.scalars(select(Task.created_by_id).where(Task.board_id == board_id)).all()
    )
    involved_ids |= set(
        db.session.scalars(
            select(Task.assigned_to_id).where(
                Task.board_id == board_id, Task.assigned_to_id.is_not(None)
            )
        ).all()
    )
    involved_ids.discard(None)
    users = (
        db.session.scalars(select(User).where(User.id.in_(involved_ids)).order_by(User.username)).all()
        if involved_ids
        else []
    )
    if user_id not in {u.id for u in users}:
        user_id = None

    query = select(Task).where(Task.board_id == board_id)
    if q:
        query = query.where(Task.name.ilike(f"%{q}%"))
    if user_id:
        query = query.where(
            (Task.created_by_id == user_id) | (Task.assigned_to_id == user_id)
        )

    order = Task.code.desc() if sort == "desc" else Task.code.asc()

    total = db.session.scalar(select(func.count()).select_from(query.subquery()))
    pages = max(1, -(-total // TASKS_PER_PAGE))
    page = min(max(request.args.get("page", 1, type=int), 1), pages)
    pagination = db.paginate(
        query.order_by(order, Task.id), page=page, per_page=TASKS_PER_PAGE, error_out=False
    )

    response = make_response(
        render_template(
            "board_detail.html",
            board=board,
            pagination=pagination,
            tasks=pagination.items,
            users=users,
            q=q,
            user_id=user_id,
            sort=sort,
        )
    )

    return response

@board_view.route("/boards/<int:board_id>/edit/", methods=["GET", "POST"])
def board_edit(board_id):
    board = Board.query.get_or_404(board_id)
    form = BoardEditForm(obj=board, exclude_board_id=board.id)
    if form.validate_on_submit():
        board.name = form.name.data
        board.prefix = form.prefix.data.strip() or None
        db.session.commit()
        flash("Board updated.", "success")
        return redirect(url_for("board_view.board_detail", board_id=board.id))
    return render_template("board_edit.html", form=form, board=board)


@board_view.route("/boards/create/", methods=["GET", "POST"])
def board_create():
    form = BoardCreateForm()
    if form.validate_on_submit():
        print(request.form)
        new_board = Board(
            name=request.form.get("name"),
            prefix=form.prefix.data.strip() or None,
        )
        db.session.add(new_board)
        db.session.commit()
        return redirect(url_for("board_view.board_detail", board_id=new_board.id))
    return render_template("board_create.html", form=form)
