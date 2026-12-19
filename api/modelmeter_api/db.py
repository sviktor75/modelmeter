"""SQLAlchemy models. JSON columns map to JSONB on Postgres, JSON on SQLite."""
from __future__ import annotations

import os

from sqlalchemy import (BigInteger, Column, DateTime, Float, ForeignKey, Integer,
                        JSON, String, Text, create_engine, func)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

JSONType = JSON().with_variant(JSONB, "postgresql")

BASE = declarative_base()


def engine_from_env():
    url = os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://modelmeter:modelmeter@127.0.0.1:5432/modelmeter",
    )
    eng = create_engine(url, pool_pre_ping=True)
    return eng


class Machine(BASE):
    __tablename__ = "machines"
    id = Column(Integer, primary_key=True)
    fingerprint = Column(String(64), unique=True, nullable=False)
    cpu_model = Column(String)
    ram_bytes = Column(BigInteger)
    gpu_summary = Column(String)
    hw = Column(JSONType)
    first_seen = Column(DateTime(timezone=True), server_default=func.now())


class Model(BASE):
    __tablename__ = "models"
    id = Column(Integer, primary_key=True)
    slug = Column(String, unique=True, nullable=False)
    name = Column(String)
    family = Column(String)
    params = Column(String)
    quantization = Column(String)
    context_length = Column(Integer)
    source_url = Column(String)


class Run(BASE):
    __tablename__ = "runs"
    id = Column(Integer, primary_key=True)
    payload_hash = Column(String(64), unique=True, nullable=False)
    machine_id = Column(ForeignKey("machines.id"), index=True)
    model_id = Column(ForeignKey("models.id"), index=True)
    submitter = Column(String)
    status = Column(String)
    suite_version = Column(String)
    runner_version = Column(String)
    backend = Column(String)
    backend_version = Column(String)
    started_at = Column(String)
    finished_at = Column(String)
    notes = Column(Text)
    start_script = Column(Text)
    server_cmdline = Column(Text)
    raw = Column(JSONType)
    received_at = Column(DateTime(timezone=True), server_default=func.now())
    machine = relationship("Machine")
    model = relationship("Model")
    cases = relationship("CaseResult", back_populates="run",
                         cascade="all, delete-orphan")


class RunComment(BASE):
    __tablename__ = "run_comments"
    id = Column(Integer, primary_key=True)
    run_id = Column(ForeignKey("runs.id"), index=True)
    author = Column(String)
    text = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class CaseResult(BASE):
    __tablename__ = "case_results"
    id = Column(Integer, primary_key=True)
    run_id = Column(ForeignKey("runs.id"), index=True)
    case_name = Column(String, index=True)
    kind = Column(String)
    size = Column(Integer)
    prompt_tokens = Column(Integer)
    prefill_med = Column(Float)
    prefill_sd = Column(Float)
    ttft_med_ms = Column(Float)
    decode_med = Column(Float)
    decode_sd = Column(Float)
    itl_p95_ms = Column(Float)
    vram_peak_bytes = Column(BigInteger)
    power_avg_w = Column(Float)
    cpu_avg = Column(Float)
    status = Column(String)
    run = relationship("Run", back_populates="cases")


Session = sessionmaker()
