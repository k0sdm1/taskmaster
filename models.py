from datetime import datetime, timezone

from flask import Flask
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import ForeignKey, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from werkzeug.security import generate_password_hash, check_password_hash


class Base(DeclarativeBase):
    pass


db = SQLAlchemy(model_class=Base)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    is_superuser: Mapped[bool] = mapped_column(nullable=True, default=False)
    is_admin: Mapped[bool] = mapped_column(nullable=True, default=False)

    created_tasks: Mapped[list["Task"]] = relationship(
        back_populates="created_by",
        foreign_keys="Task.created_by_id"
    )

    tasks_working_on: Mapped[list["Task"]] = relationship(
        back_populates="assigned_to",
        foreign_keys="Task.assigned_to_id"
    )

    api_tokens: Mapped[list["ApiToken"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Task(db.Model):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(unique=True, index=True)
    name: Mapped[str] = mapped_column(unique=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(default="backlog")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_by: Mapped["User"] = relationship(
        back_populates="created_tasks",
        foreign_keys=[created_by_id],
    )
    assigned_to_id: Mapped[int | None] = mapped_column(
       ForeignKey("users.id"),
       nullable=True,
    )
    assigned_to: Mapped["User"] = relationship(
        back_populates="tasks_working_on",
        foreign_keys=[assigned_to_id],
    )

    position_before: Mapped[str] = mapped_column(nullable=True)
    position_after: Mapped[str] = mapped_column(nullable=True)
    position: Mapped[int] = mapped_column(nullable=True)

    board_id: Mapped[int | None] = mapped_column(
       ForeignKey("boards.id"),
       nullable=True,
    )
    board: Mapped["Board"] = relationship(
        back_populates="tasks",
        foreign_keys=[board_id],
    )


class Board(db.Model):
    __tablename__ = "boards"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    prefix: Mapped[str | None] = mapped_column(nullable=True)
    tasks: Mapped[list["Task"]] = relationship(
        back_populates="board",
        foreign_keys="Task.board_id"
    )


class ApiToken(db.Model):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    user: Mapped["User"] = relationship(back_populates="api_tokens")
    name: Mapped[str] = mapped_column()
    token_prefix: Mapped[str] = mapped_column()
    token_hash: Mapped[str] = mapped_column(unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(timezone.utc)
    )
    last_used_at: Mapped[datetime | None] = mapped_column(nullable=True)

    def __repr__(self):
        return f"<ApiToken {self.name} ({self.token_prefix}...) for user {self.user_id}>"