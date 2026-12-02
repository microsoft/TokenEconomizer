"""Split Claude Code tool evidence by repository before learning micro-skills."""
import os
import re

from ..trace import SHELL_TOOLS, claude_calls, tool_kind
from ..trace.claude import write_claude_calls
from .paths import BY_DIR, REPO_ENV, repo_identity


_LEADING_CD = re.compile(
    r'''^\s*cd\s+(?:--\s+)?(?:"([^"$`]+)"|'([^']+)'|([^\s;&|$`'"*?\[\]{}()]+))\s*&&\s*''')


def _within(path, root):
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:  # Different Windows drives.
        return False


def partition(ctx, transcript, workdir):
    """Return the temporary micro-skills trace for each repository seen in a session."""
    env = dict(ctx.env)
    env.pop(REPO_ENV, None)  # A launch override must not become another checkout's identity.
    launch_root = os.path.realpath(ctx.repo.root)
    launch_key = repo_identity(launch_root, env).key
    identities = {}
    groups = {}

    def identify(cwd):
        if cwd not in identities:
            repo = repo_identity(cwd, env) if os.path.isdir(cwd) else None
            identities[cwd] = repo if repo is not None and repo.how != BY_DIR else None
        repo = identities[cwd]
        if repo is None:
            return ctx.repo if _within(cwd, launch_root) else None
        return ctx.repo if repo.key == launch_key else repo

    with open(transcript, encoding="utf-8", errors="replace") as fh:
        calls = claude_calls(fh)
    for name, args, output, ok, cwd in calls:
        cwd = (os.path.realpath(cwd) if cwd and "\0" not in cwd and os.path.isabs(cwd)
               else launch_root)
        repo = identify(cwd)
        if tool_kind(name) in SHELL_TOOLS and isinstance(args, dict):
            key = "command" if "command" in args else "cmd"
            text = args.get(key)
            match = _LEADING_CD.match(text) if isinstance(text, str) else None
            if match and "cd: " not in output:
                target = next(path for path in match.groups() if path is not None)
                if "\0" not in target and not target.startswith(("~", "-")):
                    target = os.path.realpath(os.path.join(cwd, target))
                    target_repo = identify(target)
                    if target_repo is None or repo is None or target_repo.key != repo.key:
                        repo, cwd = target_repo, target
                        args = dict(args, **{key: text[match.end():]})
        if repo is not None:
            primary, evidence = groups.setdefault(repo.key, (repo, []))
            checkout = identities[cwd]
            if checkout is not None:
                relative = os.path.relpath(cwd, checkout.root)
                cwd = os.path.normpath(os.path.join(primary.root, relative))
            evidence.append((name, args, output, ok, cwd))

    runs = {}
    for repo, evidence in groups.values():
        run = os.path.join(workdir, f"facts-{repo.key}")
        os.mkdir(run)
        write_claude_calls(os.path.join(run, "transcript.jsonl"), evidence)
        runs[repo] = run
    return runs
