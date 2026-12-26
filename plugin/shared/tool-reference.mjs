// The host supplies a request-scoped lookup for a read-only schema query.
// Never use the suggestion to select a tool for execution.
export function matchesQualifiedAlias(id, candidate) {
  if (typeof id !== "string" || typeof candidate !== "string" || candidate.length > 256) return false;
  const match = /^mcp:([A-Za-z][A-Za-z0-9_-]{0,29}):\1__([A-Za-z0-9_-]+)$/.exec(candidate);
  if (!match || match[1].includes("__") || match[2].includes("__")) return false;
  const [, server, tool] = match;
  return id === `mcp:${server}:${tool}` || id === `mcp:${server}__${tool}`;
}

export function repairDescriptionId(id, lookup, parts) {
  if (typeof id !== "string" || id.length > 65536 ||
      lookup?.id !== id || lookup.status !== "unknown") return;
  const candidate = lookup.candidateId;
  if (lookup.references === undefined && matchesQualifiedAlias(id, candidate)) return candidate;
  if (typeof candidate !== "string" || !candidate || candidate.length > 256 ||
      /\s/.test(candidate) || !id.startsWith(candidate)) return;

  // A pair needs host evidence for both names from the same catalog. Recheck
  // their order against the original request before accepting either one.
  const refs = lookup.references;
  if (refs !== undefined) {
    if (!Array.isArray(refs) || refs.length !== 2 || !refs.includes(candidate)) return;
    const [first, second] = refs;
    if ([first, second].some(ref => typeof ref !== "string" || !ref || ref.length > 256 || /[\s,]/.test(ref))) return;
    const comma = id.indexOf(",");
    if (comma < 0 || comma !== id.lastIndexOf(",") || id.slice(0, comma).trimEnd() !== first) return;
    const right = id.slice(comma + 1).trimStart();
    if (!right.startsWith(second)) return;
    const extra = right.slice(second.length);
    if (extra && extra !== "." && (!/^\.\s+\S/.test(extra) || hasOtherReference(extra))) return;
    if (first === second) return candidate;
    const variant = first === candidate ? second : first;
    if (!variant.startsWith(candidate)) return;
    id = variant;
  }

  const tail = id.slice(candidate.length);
  if (/^\s*,/.test(tail)) return;
  if (/^\s+\S/.test(tail)) return hasOtherReference(tail) ? undefined : candidate;

  const { namespaceSuffix, localName, separator = "__" } = parts ?? {};
  if (!isSegment(namespaceSuffix) || !isSegment(localName) ||
      typeof separator !== "string" || !separator || separator.length > 8) return;
  const suffix = "-" + namespaceSuffix;
  const repeated = "-" + localName.slice(localName.indexOf("_") + 1);
  const fragment = suffix + separator + localName;
  if (!candidate.endsWith(fragment)) return;
  if (refs === undefined && localName.includes("_") && repeated.startsWith(suffix + "_") &&
      repeated.length > 1 && tail.length >= repeated.length * 3 && tail.startsWith(repeated)) {
    for (let i = 0; i < tail.length; i++) {
      if (tail[i] !== repeated[i % repeated.length]) return;
    }
    return candidate;
  }
  if (tail === suffix && id.length <= 256) return candidate;
  if (refs !== undefined || !tail.startsWith(fragment)) return;

  const rest = tail.slice(fragment.length);
  if (hasOtherReference(rest)) return;
  if (/^-[A-Za-z0-9_]+\s+\S/.test(rest)) return candidate;

  // A cut-off repetition may end midway through the last copy. Check every
  // character so a different reference after a long run cannot be discarded.
  const unit = "-" + localName;
  const start = rest.indexOf("-");
  if (start < 0 || start > 256 || !/^[A-Za-z0-9_]*$/.test(rest.slice(0, start)) ||
      rest.length - start < 3 * unit.length) return;
  for (let i = start; i < rest.length; i++) {
    if (rest[i] !== unit[(i - start) % unit.length]) return;
  }
  return candidate;
}

function isSegment(value) {
  return typeof value === "string" && value.length <= 256 && /^[A-Za-z0-9_-]+$/.test(value);
}

function hasOtherReference(text) {
  return /:|__|[A-Za-z0-9_][./][A-Za-z0-9_]/.test(text);
}
