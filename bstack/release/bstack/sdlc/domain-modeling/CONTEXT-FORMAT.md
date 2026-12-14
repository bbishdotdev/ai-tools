# Glossary format

Follow the project's documented layout. Check for a root `GLOSSARY-MAP.md` or `CONTEXT-MAP.md` and follow the owning context's link. In a single context, use the existing `GLOSSARY.md` or `CONTEXT.md`. Confirm legacy files actually define domain language. Some hold agent instructions instead.

Preserve existing names and links. If sources disagree about ownership or meaning, surface the conflict to the decision owner before changing terms. For a new published glossary, default to `GLOSSARY.md`. Add a `GLOSSARY-MAP.md` only for distinct contexts. Keep private drafts under the [domain modeling policy](INSTRUCTIONS.md).

```markdown
# Ordering

The language used to describe orders and their fulfillment.

## Language

**Order**: A customer's request for specific goods under agreed terms.
_Avoid_: Purchase, transaction

**Invoice**: A request for payment after delivery.
_Avoid_: Bill, payment request
```

Pick a canonical term and list misleading alternatives under `_Avoid_`. Keep each definition to one or two sentences. Include concepts particular to this domain; generic programming vocabulary does not belong here. Group terms only when real clusters emerge. Keep implementation decisions, task lists, and exploratory notes elsewhere.

When the project has multiple contexts, its context map names each, links its glossary, and describes meaningful relationships. The same word may legitimately have different meanings across contexts; clarify the owning context instead of forcing a global definition.
