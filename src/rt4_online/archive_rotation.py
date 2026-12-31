"""Private archive operation. No web caller or production authorizer before RT4-065."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import archive_replacement, rotation
from .archive import ArchiveMember
from .archive_staging import Batch, validate
from .datasets import ViewerError


def publish(imports, active, selected, *, authorize=None):
    """Require independent server-side approval of this exact revision and plan.

    The caller supplies a trusted reviewer, never request fields. The reviewer
    sees every target and net shift before any write and returns an actor or
    declines. A retry against a replaced file fails its original digest check.
    """
    if authorize is None or not imports.replacements:
        raise ViewerError("read_only", "Archive rotation writes are disabled.", 403)
    if not selected or len(set(selected)) != len(selected):
        raise ViewerError("selection", "Select distinct edited observations.")
    plan = []
    for key in selected:
        row = active.dataset.spectrum(key)
        member = row.rotation_template
        shifts = rotation.shifts(row)
        if (not isinstance(member, ArchiveMember) or member.root != imports.archive.root
                or shifts.i is not None or shifts == rotation.ORIGINAL):
            raise ViewerError("selection", "Select archive edits with derived Stokes only.")
        plan.append(dict(id=key, path=str(member.path), previous_sha256=member.sha256,
                         channels=len(row.i_tab), offsets={p: n for p, n in (
                             ("LHC", shifts.left), ("RHC", shifts.right)) if n}))
    review = dict(revision=active.revision, count=len(plan), convention="new[i] = old[(i + offset) % N]",
                  observations=plan)
    actor = authorize(review)
    if not isinstance(actor, str) or not actor.strip():
        raise ViewerError("read_only", "Rotation approval declined.", 403)
    inventory = imports.catalogue.inventory()
    with TemporaryDirectory(dir=imports.root) as scratch:
        batch = Batch(Path(scratch), revision=uuid4().hex)
        for key in selected:
            row = active.dataset.spectrum(key)
            member = row.rotation_template
            payload = rotation.product(row).rotation_template
            batch.entries[key], _ = validate(batch.path / key, member.filename, BytesIO(payload), len(payload))
            batch.targets[key] = (str(member.path), member.sha256)
        return archive_replacement.publish(imports.archive, inventory, batch, selected, "internal",
                                           rotation=dict(review, actor=actor))
