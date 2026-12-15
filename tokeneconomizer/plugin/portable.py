"""Explicit CLI exchange of test runner repairs. Hooks never open this file."""
import json
import os
import secrets
import stat
from contextlib import contextmanager

from ..microskills import EnvFactsDistiller, portable
from . import paths
from .adapter import detect_vocabulary
from .store import Store

DIRECTORY = ".tokeneconomizer"
FILENAME = "facts.json"
MAX_BYTES = 64 * 1024


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key in facts.json")
    return obj


@contextmanager
def _target(ctx, create):
    """Pin the checkout directory while opening and replacing files inside it.

    Windows has no dir_fd. Refuse reparse points (including junctions) there.
    """
    root = os.path.realpath(ctx.repo.root)
    if not paths.is_git_entry(os.path.join(root, ".git")):
        raise ValueError("portable facts require a git checkout")
    parent = os.path.join(root, DIRECTORY)
    if os.path.realpath(parent) == os.path.realpath(ctx.root):
        raise ValueError("the portable directory is the private state directory")
    if create:
        os.makedirs(parent, exist_ok=True)
    info = os.lstat(parent)
    if not stat.S_ISDIR(info.st_mode) or _reparse(info):
        raise ValueError("expected a real .tokeneconomizer directory, not a link")
    if os.name == "nt":
        yield os.path.join(parent, FILENAME), None
    else:
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield FILENAME, fd
        finally:
            os.close(fd)


def _reparse(info):
    return getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _read(name, directory):
    info = os.lstat(name, dir_fd=directory)
    if not stat.S_ISREG(info.st_mode) or _reparse(info):
        raise ValueError("expected a regular facts.json file, not a link or special file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as fh:
        data = fh.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("facts.json exceeds 64 KiB")
    return portable.validate(json.loads(data.decode("utf-8"), object_pairs_hook=_unique))


def _write(name, directory, records):
    tmp = name + "." + secrets.token_hex(8) + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"version": 1, "facts": records}, fh, sort_keys=True, indent=2)
            fh.write("\n")
        os.replace(tmp, name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        try:
            os.unlink(tmp, dir_fd=directory)
        except FileNotFoundError:
            pass


def _merge(base, ours, theirs):
    """Apply only changes since our last export. Never silently resolve a conflict."""
    merged = dict(theirs)
    for fid in sorted(base.keys() | ours.keys()):
        before, after = base.get(fid), ours.get(fid)
        if before == after:
            continue
        if theirs.get(fid) not in (before, after):
            raise ValueError(f"conflicting repair for {fid} in facts.json; review it first")
        if after is None:
            merged.pop(fid, None)
        else:
            merged[fid] = after
    return merged


def _export(ctx, layer):
    ours = portable.selected(layer)
    # Clones share a learning store but can have different versions of the tracked file.
    key = paths.digest(os.path.realpath(ctx.repo.root))
    # Keep the merge baseline inside this host's repo state, where repos migrate/merge
    # carries it. mechanisms filenames are normalized by repository name.
    snapshot = os.path.join("portable", f"export-{key}.json")
    base = ctx.store.read(snapshot) or {}
    with _target(ctx, create=True) as (name, directory):
        try:
            theirs = _read(name, directory)
        except FileNotFoundError:
            theirs = None
        merged = ours if theirs is None else _merge(base, ours, theirs)
        if merged != theirs:
            _write(name, directory, merged)
        if base != ours:
            ctx.store.write(snapshot, ours)
    return sorted(merged)


def transfer(ctx, action):
    """Serialize exports across hosts and local changes with folding and forgetting."""
    repo = Store(os.path.dirname(ctx.store.base))
    with repo.locked("portable") as got:
        if not got:
            raise RuntimeError("another transfer is in progress; try again shortly")
        with ctx.store.locked("mechanisms") as got:
            if not got:
                raise RuntimeError("a fold holds the learning state; try again shortly")
            layer = EnvFactsDistiller.load(
                ctx.repo.label, ctx.mech_dir,
                vocab=detect_vocabulary(ctx.repo.root, ctx.config.vocabulary),
                max_facts=ctx.config.microskills_max_facts,
                max_tokens=ctx.config.microskills_max_tokens)
            if action == "export":
                return _export(ctx, layer)
            with _target(ctx, create=False) as target:
                added = portable.seed(layer, _read(*target))
            if added:
                layer.save(ctx.mech_dir)
            return added
