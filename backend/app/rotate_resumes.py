"""Rotate stored resume ciphertexts to the dedicated encryption key."""

from __future__ import annotations

import argparse
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infra.db import get_sync_engine
from app.models import UserResume
from app.services.users.resume import (
    ResumeProcessingError,
    decrypt_resume_text,
    decrypt_resume_text_dedicated,
    encrypt_resume_text,
)


def rotate_resumes(*, apply: bool, batch_size: int = 100) -> tuple[int, int, list[UUID]]:
    """Re-encrypt every resume under the current key.

    Returns (scanned, rotated, ids that could not be decrypted). A row that
    fails to decrypt is reported and skipped rather than aborting the run, so
    one bad row cannot hide the state of all the others. Each row is locked
    while it is rewritten: without the lock, a resume uploaded between the
    read and the batch commit was overwritten with its previous text.
    """
    scanned = 0
    rotated = 0
    failed: list[UUID] = []
    with Session(get_sync_engine()) as session:
        resume_ids = session.scalars(
            select(UserResume.id)
            .where(UserResume.encrypted_resume_text.is_not(None))
            .order_by(UserResume.id)
        ).all()
        session.rollback()
        for resume_id in resume_ids:
            stmt = select(UserResume).where(UserResume.id == resume_id)
            if apply:
                stmt = stmt.with_for_update()
            resume = session.scalars(stmt).one_or_none()
            if resume is None or not resume.encrypted_resume_text:
                continue
            scanned += 1
            try:
                plaintext = decrypt_resume_text(resume.encrypted_resume_text)
            except ResumeProcessingError:
                failed.append(resume_id)
                continue
            rotated_ciphertext = encrypt_resume_text(plaintext)
            decrypt_resume_text_dedicated(rotated_ciphertext)
            rotated += 1
            if apply:
                resume.encrypted_resume_text = rotated_ciphertext
                if rotated % batch_size == 0:
                    session.commit()
        if apply:
            session.commit()
        else:
            session.rollback()
    return scanned, rotated, failed


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Re-encrypt stored resumes under RESUME_ENCRYPTION_KEY (dry-run by default). "
            "When replacing the key, keep the old one in RESUME_ENCRYPTION_KEYS_PREVIOUS "
            "until this reports no failures."
        )
    )
    parser.add_argument("--apply", action="store_true", help="Persist the rotated ciphertexts")
    parser.add_argument("--batch-size", type=int, default=100)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be at least 1")
    scanned, rotated, failed = rotate_resumes(apply=args.apply, batch_size=args.batch_size)
    mode = "applied" if args.apply else "dry-run"
    print(f"Resume rotation {mode}: scanned={scanned} verified={rotated} undecryptable={len(failed)}")
    if failed:
        print(
            "These resume ids could not be decrypted with any configured key "
            "(is the previous key in RESUME_ENCRYPTION_KEYS_PREVIOUS?):"
        )
        for resume_id in failed:
            print(f"  {resume_id}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
