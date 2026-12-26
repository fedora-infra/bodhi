# Copyright © 2027 Mattia Verga
#
# This file is part of Bodhi.
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.

"""
Make security digests for active releases.

This script is responsible to produce security digest files to be consumed
by security scanners.

It should be run once per day.
"""

import gzip
import json
import logging
import os
import re
import tempfile
from datetime import UTC, datetime

from bodhi.server import models
from bodhi.server.config import config
from bodhi.server.util import security_digest_filename
from sqlalchemy.orm import selectinload

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
SCHEMA_FILENAME = f"security-digest-V{SCHEMA_VERSION}.schema.json"
CVE_RE = re.compile(r"\bCVE-\d{4}-\d{4,}\b", re.IGNORECASE)


def _schema_url():
    """Return the URL of the digest schema served by this Bodhi version."""
    base = config["base_address"].rstrip("/")
    return f"{base}/schemas/{SCHEMA_FILENAME}"


def _cves(bugs):
    """Return the sorted CVE ids found in the titles of the bugs."""
    found = {cve.upper() for bug in bugs for cve in CVE_RE.findall(bug.title or "")}
    return sorted(found, key=lambda c: tuple(int(n) for n in c.split("-")[1:]))


def _iso(dt):
    """Convert Bodhi datetime naive UTC in ISO 8601 with Z."""
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _serialize(update):
    """Serialize Bodhi Update."""
    return {
        "id": update.alias,
        "title": update.get_title(nvr=True, beautify=True),
        "builds": [b.nvr for b in update.builds],
        "severity": update.severity.value if update.severity else "unspecified",
        "bugs": [{"id": b.bug_id, "title": b.title, "url": b.url} for b in update.bugs],
        "cves": _cves(update.bugs),
        "date_submitted": _iso(update.date_submitted),
        "date_stable": _iso(update.date_stable),
    }


def _write_atomic(path, data):
    """Write in temp file, then atomically move to final destination."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        # Digests are public data served by the web pods, which may run as a different user.
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _make_digest(release, out_dir):
    updates = (
        models.Update.query.filter(models.Update.release == release)
        .filter(models.Update.type == models.UpdateType.security)
        .filter(models.Update.status == models.UpdateStatus.stable)
        .options(selectinload(models.Update.builds), selectinload(models.Update.bugs))
        .order_by(models.Update.date_stable.desc().nulls_last(), models.Update.alias)
    )
    items = [_serialize(u) for u in updates]
    doc = {
        "schema_version": SCHEMA_VERSION,
        "schema_url": _schema_url(),
        "release": release.name,
        "generated_at": _iso(datetime.now(UTC)),
        "count": len(items),
        "updates": items,
    }
    raw = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode()
    gz = gzip.compress(raw, compresslevel=9, mtime=0)

    base = os.path.join(out_dir, security_digest_filename(release.name.lower()))
    _write_atomic(base, gz)
    log.info("Security digest for %s: %d updates", release.name, len(items))


def main():
    """Make security digests for active releases."""
    out_dir = config["security_digest_dir"]
    if not os.path.isdir(out_dir) or not os.access(out_dir, os.W_OK):
        raise RuntimeError(f"security_digest_dir {out_dir!r} does not exist or is not writable")

    excluded = config["security_digest_excluded_rels"]
    active_states = (
        models.ReleaseState.current,
        models.ReleaseState.pending,
        models.ReleaseState.frozen,
    )
    releases = (
        models.Release.query.filter(models.Release.state.in_(active_states))
        .filter(models.Release.name.not_in(excluded))
        .order_by(models.Release.name)
        .all()
    )
    for release in releases:
        try:
            _make_digest(release, out_dir)
        except Exception:
            log.exception("Failed to build security digest for %s", release.name)
