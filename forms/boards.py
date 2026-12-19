from flask_wtf import FlaskForm
from wtforms import StringField, SubmitField, EmailField, ValidationError, TextAreaField, SelectField
from wtforms.validators import DataRequired, Email

from models import Board


class BoardForm(FlaskForm):
    name = StringField("board name", validators=[DataRequired()])
    prefix = StringField("task prefix", default="TM")

class BoardCreateForm(BoardForm):
    submit = SubmitField("create board")

    def validate_name(self, field):
        if Board.query.filter_by(name=field.data).first():
            raise ValidationError("Board name already in use.")


class BoardEditForm(BoardForm):
    submit = SubmitField("save changes")

    def __init__(self, *args, exclude_board_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.exclude_board_id = exclude_board_id

    def validate_name(self, field):
        query = Board.query.filter_by(name=field.data)
        if self.exclude_board_id is not None:
            query = query.filter(Board.id != self.exclude_board_id)
        if query.first():
            raise ValidationError("Board name already in use.")
