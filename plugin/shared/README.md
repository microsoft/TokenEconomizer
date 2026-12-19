# Repairing a tool description request

A model can append prose or repeat part of a name in a schema lookup. An adapter that
sees the live catalog before a read-only description request can use
[`repairDescriptionId`](./tool-reference.mjs) to check one suggestion in memory.
Importing the helper registers no hooks. It does not execute tools, send data to a
service or store the input.

```js
import { repairDescriptionId } from "./tool-reference.mjs";

const id = "weather.daily more detail";
const lookup = { id, status: "unknown", candidateId: "weather.daily" };
const repaired = repairDescriptionId(id, lookup); // "weather.daily"
```

The example shows the shape of the lookup result. In an adapter it must come from
the host's current catalog for this request. The host checks for an exact match
first, then considers visible, permitted prefixes in the same namespace. Supply a
candidate only for one unambiguous prefix. A saved catalog, model arguments or
previous call cannot establish current visibility. Recheck if the catalog changes.
Keep the normal host validation and permissions in place.

For namespaced IDs the optional third argument describes the candidate's final
namespace component and local name. For example, `notes-archive__find` uses
`{ namespaceSuffix: "archive", localName: "find" }`. The default separator is
`__`. Supplying this information enables recognition of a duplicated suffix or
a repeated qualified fragment. Without it only trailing prose is considered.

A result of `undefined` leaves handling to the host. This includes a missing or
mismatched lookup, a status other than `unknown`, an unsupported suffix, a
candidate over 256 UTF-16 code units or an input over 65,536. Do not apply a
suggestion to an execution request. Hosts with only a post-call hook cannot
repair the original request with this helper.
