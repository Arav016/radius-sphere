"""Parse and apply unified diffs (git format) without external tools.

Handles: modified, added, deleted, renamed and copied files; mode-only changes;
binary diffs (flagged, never applied); "\\ No newline at end of file"; CRLF
content; hunks whose header counts are omitted (",1" implied).

Anything not understood raises PatchError, and the caller falls back to the
conservative answer for that commit. Nothing here guesses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class PatchError(Exception):
    pass


@dataclass
class Hunk:
    old_start: int
    old_len: int
    new_start: int
    new_len: int
    # (tag, text) with tag in " ", "-", "+"; text excludes the line ending.
    lines: list[tuple[str, bytes]] = field(default_factory=list)
    # Whether the last old / new line in this hunk lacks a trailing newline.
    old_no_eol: bool = False
    new_no_eol: bool = False


@dataclass
class FilePatch:
    old_path: str | None  # None for an added file
    new_path: str | None  # None for a deleted file
    hunks: list[Hunk] = field(default_factory=list)
    binary: bool = False
    rename: bool = False
    copy: bool = False
    mode_change: bool = False

    @property
    def path(self) -> str:
        return self.new_path or self.old_path or ""

    @property
    def paths(self) -> set[str]:
        return {p for p in (self.old_path, self.new_path) if p}

    def changed_old_lines(self) -> set[int]:
        """Old-file line numbers that were removed or replaced (1-based)."""
        out: set[int] = set()
        for h in self.hunks:
            n = h.old_start
            for tag, _ in h.lines:
                if tag == "-":
                    out.add(n)
                if tag != "+":
                    n += 1
        return out

    def insertion_points(self) -> set[int]:
        """Old-file positions where lines were inserted without replacing any:
        position p means 'between old line p-1 and old line p'."""
        out: set[int] = set()
        for h in self.hunks:
            n = h.old_start if h.old_len else h.old_start + 1
            tags = [tag for tag, _ in h.lines]
            k = 0
            while k < len(tags):
                if tags[k] != "+":
                    if tags[k] in (" ", "-"):
                        n += 1
                    k += 1
                    continue
                run_start = k
                while k < len(tags) and tags[k] == "+":
                    k += 1
                before = tags[run_start - 1] if run_start else None
                after = tags[k] if k < len(tags) else None
                if before != "-" and after != "-":
                    out.add(n)
        return out

    def replaced_new_lines(self) -> set[int]:
        """New-file lines of '+' runs that directly follow or precede a '-' run."""
        out: set[int] = set()
        for h in self.hunks:
            n = h.new_start
            tags = [tag for tag, _ in h.lines]
            k = 0
            while k < len(tags):
                if tags[k] != "+":
                    if tags[k] == " ":
                        n += 1
                    k += 1
                    continue
                run_start = k
                while k < len(tags) and tags[k] == "+":
                    k += 1
                before = tags[run_start - 1] if run_start else None
                after = tags[k] if k < len(tags) else None
                if before == "-" or after == "-":
                    out.update(range(n, n + (k - run_start)))
                n += k - run_start
        return out

    def changed_new_lines(self) -> set[int]:
        out: set[int] = set()
        for h in self.hunks:
            n = h.new_start
            for tag, _ in h.lines:
                if tag == "+":
                    out.add(n)
                if tag != "-":
                    n += 1
        return out


def _mark_no_eol(h: Hunk) -> None:
    tag = h.lines[-1][0] if h.lines else " "
    if tag in (" ", "-"):
        h.old_no_eol = True
    if tag in (" ", "+"):
        h.new_no_eol = True


def _strip_prefix(raw: bytes, prefix: bytes) -> str | None:
    raw = raw.rstrip(b"\r\n")
    if b"\t" in raw:  # GNU diff may append a timestamp after a tab
        raw = raw.split(b"\t", 1)[0]
    if raw == b"/dev/null":
        return None
    if raw.startswith(b'"') and raw.endswith(b'"'):
        raw = raw[1:-1].decode("unicode_escape").encode("latin-1")
    if raw.startswith(prefix):
        raw = raw[len(prefix):]
    return raw.decode("utf-8", "surrogateescape")


def parse(data: bytes) -> list[FilePatch]:
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    files: list[FilePatch] = []
    cur: FilePatch | None = None
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if line.startswith(b"diff --git "):
            m = re.match(rb"^diff --git (\"?a/.+?\"?) (\"?b/.+\"?)\r?$", line)
            if not m:
                raise PatchError(f"bad diff header at line {i + 1}")
            cur = FilePatch(_strip_prefix(m.group(1), b"a/"), _strip_prefix(m.group(2), b"b/"))
            files.append(cur)
            i += 1
            continue
        if cur is None:
            if line.startswith(b"--- "):
                # Plain unified diff without a git header.
                cur = FilePatch(None, None)
                files.append(cur)
            else:
                i += 1  # preamble (e.g. commit message) is ignored
                continue
        if line.startswith(b"new file mode"):
            cur.old_path = None
        elif line.startswith(b"deleted file mode"):
            cur.new_path = None
        elif line.startswith(b"rename from "):
            cur.rename = True
            cur.old_path = line[len(b"rename from "):].rstrip(b"\r").decode("utf-8", "surrogateescape")
        elif line.startswith(b"rename to "):
            cur.rename = True
            cur.new_path = line[len(b"rename to "):].rstrip(b"\r").decode("utf-8", "surrogateescape")
        elif line.startswith(b"copy from "):
            cur.copy = True
            cur.old_path = line[len(b"copy from "):].rstrip(b"\r").decode("utf-8", "surrogateescape")
        elif line.startswith(b"copy to "):
            cur.copy = True
            cur.new_path = line[len(b"copy to "):].rstrip(b"\r").decode("utf-8", "surrogateescape")
        elif line.startswith((b"old mode", b"new mode")):
            cur.mode_change = True
        elif line.startswith(b"Binary files ") or line.startswith(b"GIT binary patch"):
            cur.binary = True
        elif line.startswith(b"--- "):
            cur.old_path = _strip_prefix(line[4:], b"a/")
        elif line.startswith(b"+++ "):
            cur.new_path = _strip_prefix(line[4:], b"b/")
        elif line.startswith(b"@@"):
            m = _HUNK.match(line)
            if not m:
                raise PatchError(f"bad hunk header at line {i + 1}")
            h = Hunk(
                int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 1,
                int(m.group(3)), int(m.group(4)) if m.group(4) is not None else 1,
            )
            i += 1
            old_left, new_left = h.old_len, h.new_len
            while i < n and (old_left > 0 or new_left > 0):
                body = lines[i]
                if body.startswith(b"\\"):
                    _mark_no_eol(h)
                    i += 1
                    continue
                tag = body[:1].decode("latin-1") if body else " "
                text = body[1:]
                if text.endswith(b"\r"):
                    # Keep CR as content: the file itself has CRLF endings.
                    pass
                if tag == " ":
                    old_left -= 1
                    new_left -= 1
                elif tag == "-":
                    old_left -= 1
                elif tag == "+":
                    new_left -= 1
                else:
                    raise PatchError(f"bad hunk line at line {i + 1}")
                h.lines.append((tag, text))
                i += 1
            if old_left != 0 or new_left != 0:
                raise PatchError("hunk shorter than its header says")
            while i < n and lines[i].startswith(b"\\"):
                _mark_no_eol(h)
                i += 1
            cur.hunks.append(h)
            continue
        i += 1
    for f in files:
        if f.old_path is None and f.new_path is None:
            raise PatchError("file with neither old nor new path")
    return files


def apply(old: bytes | None, fp: FilePatch) -> bytes | None:
    """Return the new content (None when the file is deleted)."""
    if fp.new_path is None:
        return None
    if fp.binary:
        raise PatchError("binary patch cannot be applied")
    src = old or b""
    if not fp.hunks:
        return src  # pure rename / copy / mode change
    old_lines = src.split(b"\n")
    trailing_newline = src.endswith(b"\n")
    if trailing_newline:
        old_lines.pop()
    out: list[bytes] = []
    pos = 0  # index into old_lines
    new_no_eol = not trailing_newline
    for h in fp.hunks:
        expected = [t for tag, t in h.lines if tag != "+"]
        start = h.old_start - 1 if h.old_len else h.old_start
        at = _locate(old_lines, expected, start, pos)
        if at is None:
            raise PatchError(f"hunk @@ -{h.old_start} does not apply to {fp.path}")
        out.extend(old_lines[pos:at])
        out.extend(t for tag, t in h.lines if tag != "-")
        pos = at + len(expected)
        if pos >= len(old_lines):
            new_no_eol = h.new_no_eol
    out.extend(old_lines[pos:])
    if pos < len(old_lines):
        new_no_eol = not trailing_newline
    body = b"\n".join(out)
    if out and not new_no_eol:
        body += b"\n"
    return body


def _locate(lines: list[bytes], expected: list[bytes], start: int, floor: int) -> int | None:
    def fits(at: int) -> bool:
        return at >= floor and lines[at:at + len(expected)] == expected

    if fits(start):
        return start
    # Search outward for an offset match (like `patch` without fuzz).
    for delta in range(1, len(lines) + 1):
        for at in (start - delta, start + delta):
            if 0 <= at <= len(lines) - len(expected) and fits(at):
                return at
        if start - delta < floor and start + delta > len(lines):
            break
    return None
