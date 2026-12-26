import { matchesQualifiedAlias } from "../shared/tool-reference.mjs";

const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
const field = key => /^[a-zA-Z_][a-zA-Z_0-9]{0,63}$/.test(key) &&
  !["__proto__", "constructor", "prototype"].includes(key);
function instant(value) {
  if (typeof value !== "string" ||
      !/^\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)$/.test(value) ||
      !Number.isFinite(Date.parse(value))) return false;
  const day = value.slice(0, 10);
  return new Date(day).toISOString().slice(0, 10) === day;
}

function dated(value) {
  return Array.isArray(value) ? value.length > 0 && value.every(instant) : instant(value);
}

function valid(type, value) {
  switch (type) {
    case "string[]": return Array.isArray(value) && value.every(item => typeof item === "string");
    case "integer": return Number.isInteger(value);
    case "number": return Number.isFinite(value);
    case "boolean": return typeof value === "boolean";
    case "object": return record(value);
    case "array": return Array.isArray(value);
    case "string": return typeof value === "string";
    default: return true;
  }
}

// Only preflight a known dispatch against its current catalog entry. Native
// validation still owns constraints such as lengths, ranges and enum values.
export function checkArguments(event, rules) {
  const { id, args = {} } = event.params ?? {};
  const contract = event.toolInputContract;
  if (event.toolName !== "dispatch_action" || typeof id !== "string" || !id.startsWith("mcp:") ||
      Object.hasOwn(event.params, "toolId") || Object.hasOwn(event.params, "name") ||
      !contract || !record(args) || !Array.isArray(rules)) return;
  const target = contract.id;
  const alias = target !== id;
  if (alias ? contract.requestedId !== id || !matchesQualifiedAlias(id, target)
            : contract.requestedId !== undefined) return;
  const matches = rules.filter(rule => rule?.id === target);
  if (matches.length !== 1 || (alias && matches[0].repairId !== true)) return;
  const { fields, required } = contract;
  if (!record(fields) || !Array.isArray(required) || Object.keys(fields).length > 64 ||
      !Object.keys(fields).every(field) || !required.every(key => Object.hasOwn(fields, key))) return;
  const { aliases = {}, appendTo = {}, integers = [], wrapStrings = [], isoDates = [] } = matches[0];
  const invalid = input => Object.keys(fields).filter(key => Object.hasOwn(input, key)
    ? !valid(fields[key], input[key]) : required.includes(key));
  if (isoDates.some(key => !Object.hasOwn(fields, key))) return;
  const failures = invalid(args);
  for (const key of isoDates) {
    if (Object.hasOwn(args, key) && !dated(args[key]) && !failures.includes(key)) failures.push(key);
  }
  if (!failures.length) {
    if (alias && Object.keys(args).every(key => Object.hasOwn(fields, key))) {
      return { params: { ...event.params, id: target } };
    }
    return;
  }
  const optional = Object.keys(fields).filter(key => !required.includes(key));
  const describe = keys => keys.map(key => key + " (" + fields[key] + ")").join(", ");
  const retry = () => ({
    block: true,
    blockReason: "Check arguments with tool_describe. Required: " +
      describe(required) + (optional.length ? ". Optional: " + describe(optional) : "") +
      ". Missing or invalid: " + failures.join(", ") + "." +
      (isoDates.length ? " Use ISO 8601 timestamps with UTC offset." : "") +
      " Retrieve missing values from an authoritative source before retrying. Never guess identifiers. Keep valid values, including optional fields. Use only the listed field names.",
  });
  const result = { ...args };
  for (const key of Object.keys(args)) {
    if (Object.hasOwn(fields, key)) continue;
    if (!field(key) || (Object.hasOwn(aliases, key) && Object.hasOwn(appendTo, key))) return retry();
    if (Object.hasOwn(appendTo, key)) continue;
    const dest = Object.hasOwn(aliases, key) && aliases[key];
    if (!dest || !Object.hasOwn(fields, dest) || Object.hasOwn(result, dest)) return retry();
    result[dest] = args[key];
    delete result[key];
  }
  for (const key of Object.keys(fields)) {
    const value = result[key];
    if (typeof value !== "string") continue;
    if (fields[key] === "string[]" && wrapStrings.includes(key) && value.trim()) result[key] = [value];
    if (fields[key] === "integer" && integers.includes(key) && /^(0|[1-9]\d*)$/.test(value) &&
        Number.isSafeInteger(Number(value))) result[key] = Number(value);
  }
  for (const [key, dest] of Object.entries(appendTo)) {
    if (!Object.hasOwn(args, key)) continue;
    if (Object.hasOwn(fields, key) || !Object.hasOwn(fields, dest) || fields[dest] !== "string[]" ||
        !Array.isArray(result[dest]) || typeof args[key] !== "string" || !args[key].trim()) return retry();
    result[dest] = [...result[dest], args[key]];
    delete result[key];
  }
  if (isoDates.some(key => !dated(result[key]))) return retry();
  if (invalid(result).length) return retry();
  return { params: { ...event.params, id: target, args: result } };
}
