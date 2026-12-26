"""The only supported way to write the family tree, so that all of it has history."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from django.apps import apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, ProtectedError
from django.utils.translation import gettext as _

from .models import Change, ChangeSet, TreeLock, TreeRecord, User, new_id


class EditConflict(Exception):
    """The edit would overwrite or break somebody else's later work."""


def _snapshot(record: TreeRecord) -> dict[str, Any]:
    return {
        field.attname: getattr(record, field.attname)
        for field in record._meta.concrete_fields
    }


def _stored(model: type[TreeRecord], pk: str) -> TreeRecord | None:
    return model._default_manager.filter(pk=pk).first()


class Editor:
    def __init__(self, user: User, undoes: ChangeSet | None) -> None:
        self.user = user
        self.undoes = undoes
        self.changeset: ChangeSet | None = None

    def save(self, record: TreeRecord) -> None:
        """Create or update a record. A stale record raises `EditConflict`."""
        stored = _stored(type(record), record.pk)
        if not record._state.adding and (
            stored is None or stored.revision != record.revision
        ):
            raise EditConflict(_("Somebody else has changed this in the meantime."))
        record.full_clean()
        before = None if stored is None else _snapshot(stored)
        if before == _snapshot(record):
            return
        record.revision = new_id()
        record.save()
        self._log(type(record), record.pk, before, _snapshot(record))

    def delete(self, record: TreeRecord) -> None:
        stored = _stored(type(record), record.pk)
        if stored is None or stored.revision != record.revision:
            raise EditConflict(_("Somebody else has changed this in the meantime."))
        before = _snapshot(stored)
        record.delete()
        self._log(type(stored), stored.pk, before, None)

    def revert(self, change: Change) -> None:
        model = apps.get_model("main", change.model)
        stored = _stored(model, change.object_id)
        conflict = EditConflict(
            _("This cannot be undone because of later changes to the same records.")
        )
        if change.after is None:
            # A deleted record has no revision to compare, so any later change to
            # it, such as an undo followed by another deletion, is a conflict.
            later = Change.objects.filter(
                model=change.model, object_id=change.object_id, id__gt=change.id
            )
            if stored is not None or later.exists():
                raise conflict
        elif stored is None or stored.revision != change.after["revision"]:
            raise conflict

        current = None if stored is None else _snapshot(stored)
        if change.before is None:
            assert stored is not None
            try:
                stored.delete()
            except ProtectedError as error:
                raise conflict from error
        else:
            restored = model(**change.before)
            restored._state.adding = stored is None
            try:
                restored.full_clean()
            except ValidationError as error:
                raise conflict from error
            restored.save()
        self._log(model, change.object_id, current, change.before)

    def _log(
        self,
        model: type[TreeRecord],
        object_id: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
    ) -> None:
        if self.changeset is None:
            self.changeset = ChangeSet.objects.create(
                user=self.user, undoes=self.undoes
            )
        Change.objects.create(
            changeset=self.changeset,
            model=model._meta.model_name,
            object_id=object_id,
            before=before,
            after=after,
        )


@contextmanager
def edit(user: User, undoes: ChangeSet | None = None) -> Iterator[Editor]:
    """Group writes into one atomic, attributed and undoable change."""
    if not user.can_edit:
        raise PermissionDenied
    with transaction.atomic():
        # This must be the first write: it holds the lock until the commit.
        if not TreeLock.objects.filter(pk=1).update(edits=F("edits") + 1):
            raise RuntimeError("The tree lock row is missing; run the migrations.")
        yield Editor(user, undoes)


def undo(user: User, changeset: ChangeSet) -> None:
    with edit(user, undoes=changeset) as editor:
        for change in changeset.changes.order_by("-id"):
            editor.revert(change)
