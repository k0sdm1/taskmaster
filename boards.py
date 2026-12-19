from app import db
from forms.boards import BoardCreateForm, BoardEditForm
from models import Board, Task
from sqlalchemy import func, select
from flask import Blueprint, flash, make_response, redirect, render_template, request, url_for

board_view = Blueprint('board_view', __name__)

BOARDS_PER_PAGE = 12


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
    tasks = board.tasks

    response = make_response(render_template("board_detail.html", board=board, tasks=tasks))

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
