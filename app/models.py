"""Модель данных по ТЗ, раздел 6."""
from datetime import date, datetime, timezone

from sqlalchemy import (Boolean, false, JSON, Date, DateTime, ForeignKey, Index, Integer,
                        Numeric, String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

def now() -> datetime:
    return datetime.now(timezone.utc)


class Person(Base):
    __tablename__ = "persons"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wikidata_id: Mapped[str] = mapped_column(String(16), unique=True)
    given_name: Mapped[str] = mapped_column(String(100), default="")
    family_name: Mapped[str] = mapped_column(String(100), default="")
    display_name: Mapped[str] = mapped_column(String(200), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    country: Mapped[str] = mapped_column(String(100), default="")
    occupation: Mapped[str] = mapped_column(String(200), default="")
    wikipedia_url: Mapped[str] = mapped_column(String(500), default="")
    photo_path: Mapped[str | None] = mapped_column(String(300))
    photo_license: Mapped[str | None] = mapped_column(String(200))
    photo_author: Mapped[str | None] = mapped_column(String(300))
    aliases: Mapped[list] = mapped_column(JSON, default=list)  # не показываются на сайте
    mentions_7d: Mapped[int] = mapped_column(Integer, default=0)
    mentions_30d: Mapped[int] = mapped_column(Integer, default=0)
    mentions_90d: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | hidden


class Round(Base):
    """Раунд голосования = сутки UTC (ТЗ, корректировка 2026-12-20)."""
    __tablename__ = "rounds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)          # дата раунда (UTC)
    week_start: Mapped[date] = mapped_column(Date, index=True)    # воскресенье недели, к которой относится раунд
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Vote(Base):
    __tablename__ = "votes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("rounds.id"))
    token_hash: Mapped[str] = mapped_column(String(64))
    ip_hash: Mapped[str] = mapped_column(String(64))
    plus_person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id"))  # номинации независимы: можно проголосовать только «за» или только «против»
    minus_person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id"))
    plus_comment: Mapped[str | None] = mapped_column(String(280))
    minus_comment: Mapped[str | None] = mapped_column(String(280))
    net_hash: Mapped[str | None] = mapped_column(String(64), index=True)  # HMAC подсети /24 (IPv4) или /48 (IPv6)
    base_weight: Mapped[float] = mapped_column(Numeric(4, 3), default=1, server_default="1")  # до антифрода (возраст токена)
    weight: Mapped[float] = mapped_column(Numeric(4, 3), default=1)  # итоговый: после антифрода и ручной корректировки
    weight_manual: Mapped[float | None] = mapped_column(Numeric(4, 3))  # ручная правка админа: детектор её не трогает
    plus_hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # комментарий скрыт (жалобы/админ)
    minus_hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        UniqueConstraint("round_id", "token_hash", name="uq_votes_round_token"),
        Index("ix_votes_round_ip", "round_id", "ip_hash"),
    )


class Result(Base):
    """Итоги: scope day (period_start = дата раунда) или week (period_start = воскресенье).
    rank допускает ничью (1,1,3). weighted_votes/share наружу не публикуются."""
    __tablename__ = "results"
    scope: Mapped[str] = mapped_column(String(4), primary_key=True)        # day | week
    period_start: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(5), primary_key=True)         # plus | minus
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), primary_key=True)
    weighted_votes: Mapped[float] = mapped_column(Numeric(12, 3), default=0)
    share: Mapped[float] = mapped_column(Numeric(6, 5), default=0)
    rank: Mapped[int] = mapped_column(Integer)


class Reaction(Base):
    __tablename__ = "reactions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vote_id: Mapped[int] = mapped_column(ForeignKey("votes.id"))
    side: Mapped[str] = mapped_column(String(5))  # plus | minus (чей комментарий)
    token_hash: Mapped[str] = mapped_column(String(64))
    ip_hash: Mapped[str] = mapped_column(String(64))
    value: Mapped[int] = mapped_column(Integer)  # +1 / -1
    base_weight: Mapped[float] = mapped_column(Numeric(4, 3), default=1, server_default="1")
    weight: Mapped[float] = mapped_column(Numeric(4, 3), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("vote_id", "side", "token_hash", name="uq_reaction"),)


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vote_id: Mapped[int] = mapped_column(ForeignKey("votes.id"))
    side: Mapped[str] = mapped_column(String(5))
    token_hash: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(16), default="new")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("vote_id", "side", "token_hash", name="uq_report"),)


class MentionDaily(Base):
    __tablename__ = "mentions_daily"
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), primary_key=True)
    date: Mapped[datetime] = mapped_column(Date, primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class FraudStat(Base):
    __tablename__ = "fraud_stats"
    round_id: Mapped[int] = mapped_column(ForeignKey("rounds.id"), primary_key=True)
    metric: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[float] = mapped_column(Numeric(14, 3), default=0)


class Admin(Base):
    __tablename__ = "admins"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    login: Mapped[str] = mapped_column(String(64), unique=True)
    totp_secret: Mapped[str] = mapped_column(String(64))  # shortcut: в открытом виде; шифровать при выходе в прод
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AdminLog(Base):
    __tablename__ = "admin_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TakedownRequest(Base):
    __tablename__ = "takedown_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"))
    message: Mapped[str] = mapped_column(Text)
    contact: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(16), default="new")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MentionHourly(Base):
    """Упоминания в новостях по часам (GDELT GKG, файлы раз в 15 мин) — для облака тегов за 24 ч."""
    __tablename__ = "mentions_hourly"
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), primary_key=True)
    hour: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)
