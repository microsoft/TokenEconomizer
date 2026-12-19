// The host supplies a request-scoped lookup for a read-only schema query.
// Never use the suggestion to select a tool for execution.
export function repairDescriptionId(id, lookup, parts) {
  if (typeof id !== "string" || id.length > 65536 ||
      lookup?.id !== id || lookup.status !== "unknown") return;
  const candidate = lookup.candidateId;
  if (typeof candidate !== "string" || !candidate || candidate.length > 256 ||
      /\s/.test(candidate) || !id.startsWith(candidate)) return;

  const tail = id.slice(candidate.length);
  if (/^\s+\S/.test(tail)) return hasOtherReference(tail) ? undefined : candidate;

  const { namespaceSuffix, localName, separator = "__" } = parts ?? {};
  if (!isSegment(namespaceSuffix) || !isSegment(localName) ||
      typeof separator !== "string" || !separator || separator.length > 8) return;
  const suffix = "-" + namespaceSuffix;
  const fragment = suffix + separator + localName;
  if (!candidate.endsWith(fragment)) return;
  if (tail === suffix && id.length <= 256) return candidate;
  if (!tail.startsWith(fragment)) return;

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
