# Security and data handling

Use a disposable project and synthetic data first. Treat anyone with write access to this project, the current user account, the client, the server executables or their configuration as trusted. This is not a boundary between users on the same account.

- **Inspect starts a process.** Read the executable and arguments in `.mcp.json` before inspecting. A malicious local process can lie, read files or cause side effects. Metadata such as `readOnlyHint` is not proof of behavior.
- **Access is broad unless you narrow it.** A named read grant permits every valid argument by default. For finite scopes, use `records` for every approved alias and pin identity, tenant and all result fields. Any authorized request can already have reached its server before a wrong response is rejected. The guard checks structure and values, not the meaning of prose.
- **Local state persists.** The skill lives under `.claude/skills/tracefold-judgment/`. Private project state under `~/.tracefold/` can contain raw inputs, answers, tool results and provider approval data. Keep it out of version control. `tracefold revoke` invalidates the grant but does not erase files or cancel in-flight calls.
- **Review every export.** Live agent use sends context to the configured model. Compilation can additionally send the reviewed packet to Codex or Claude Opus. Opt-in Jev classification requires per-request approval. An account login is not a billing limit. Never use secrets or customer data in a demonstration. The local demo uses neither service.
- **Fail closed.** A program that no longer matches its grant can stop. Check the original operation and permissions before deciding whether to use ordinary reads. Replaying a successful example is not a correctness proof for every future request.

Do not put private traces, credentials, or personal data in issues. For a sensitive report, use GitHub’s private vulnerability reporting option if enabled; otherwise ask the maintainer for a private channel without disclosing details.

## Local search and portable programs

LanceDB stores programs, descriptions and search data under the private project state. Each grant has a separate registry and local approval fingerprints. Do not copy a database as a way to share tools. The fingerprints detect mismatches, not malicious changes by someone with write access to your account. Old grant files, database versions and migration sources may persist.

`tracefold setup-search` fetches only the pinned tokenizer and quantized ONNX model from Hugging Face and verifies their sizes and SHA-256 digests. Normal search uses local data. Treat manually supplied model directories as trusted code.

`tracefold export` writes a new file, not a network request. Inspect names, paths inside the program, descriptions and parameter schemas for sensitive information before sharing. A checksum is not a signature. Only import files from sources you trust. Matching schemas do not guarantee matching semantics. A program can pass one read’s result to another server, and an import test makes real requests even if you later decline registration. Review every destination and limit grants first. A successful test covers one input only.

## Codex and optional ranking

A live [Codex task](docs/codex.md) sends the task, exposed tool definitions and results to the model. Review the project, account and grant before starting. Signing in does not approve compilation or sharing.

`tracefold codex --jev` separately offers to send the request and a shortlist of tool names, descriptions and required argument names to TypeSafe. Those strings may themselves contain private data. Inspect the preview. The CLI asks for a key at the terminal only after confirmation. A refusal, unsupported response or no qualifying score uses the standard menu. This may show more tools to Codex. Search can reveal omitted reads. Never rely on ranking to enforce scope. This option is separate from `approve-jev` for model decisions inside programs.

## Composing tools

The local proposal contains the top-level calls, their arguments and results, saved tool descriptions, input schemas and dependency fingerprints. Child internals are not expanded. Check the original approved tools and their read scopes before approving a combination: data returned by one tool may flow into a different server. Follow the same review process as for ordinary tools. A single witnessed trace proves neither the intended meaning nor the safety of all possible inputs.

Every invocation resolves the saved programs under the current grant and verifies their fingerprints before the first read. Each underlying request still goes through the normal permission and result checks. Revoking the grant stops subsequent requests, not a read already in flight. A missing or changed dependency is not silently replaced by another tool with a similar name. Only straight-line reads can be combined. Compositions are not portable.
