# Third-party components

The MIT license in this repository covers Tracefold. This distribution does not bundle model weights, provider clients, container images or third-party Python distributions. The package installer resolves dependencies separately. Their own notices and terms apply.

- Core: [jsonschema](https://github.com/python-jsonschema/jsonschema), MIT.
- Demo: [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), MIT. The sample server uses that SDK and runs as a separate process.
- Registry and local search: [LanceDB](https://github.com/lancedb/lancedb) and [Tokenizers](https://github.com/huggingface/tokenizers) use Apache licensing. [NumPy](https://github.com/numpy/numpy) uses BSD-3-Clause and ships additional component notices. [ONNX Runtime](https://github.com/microsoft/onnxruntime) uses MIT and includes third-party notices. Consult the license files in the distributions you install.
- Optional runtime integrations: Claude Code, TypeSafe Jev, Docker, Node.js and the local embedding model are obtained separately. Use of their names describes interoperability, not endorsement.
- `tracefold setup-search` separately retrieves [Xenova/bge-small-en-v1.5](https://huggingface.co/Xenova/bge-small-en-v1.5), an ONNX conversion of [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5). No model weights or tokenizer files are redistributed here.
