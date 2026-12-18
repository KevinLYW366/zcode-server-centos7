// Evaluate one extracted desktop-bundle snippet inside an empty context.
// Usage: node probe_sandbox.js <snippet.js> <function> <args.json>
// args.json holds a JSON array of call arguments. The snippet must be a
// bounded, self-contained string builder: no imports, no globals, and no code
// generation.

"use strict";

const fs = require("fs");
const vm = require("vm");

const snippetPath = process.argv[2];
const functionName = process.argv[3];
const argumentsPath = process.argv[4];

function fail(message) {
    process.stderr.write("probe-sandbox: " + message + "\n");
    process.exit(1);
}

if (!snippetPath || !functionName || !argumentsPath) {
    fail("usage: probe_sandbox.js <snippet.js> <function> <args.json>");
}
if (!/^[$A-Za-z_][$0-9A-Za-z_]*$/.test(functionName)) {
    fail("function name is not an identifier");
}

const snippet = fs.readFileSync(snippetPath, "utf8");
const callArguments = JSON.parse(fs.readFileSync(argumentsPath, "utf8"));
if (snippet.length > 8192) {
    fail("snippet is too large");
}
if (/\b(import|require|process|eval|Function|globalThis)\b/.test(snippet)) {
    fail("snippet uses a forbidden token");
}
if (!Array.isArray(callArguments) || callArguments.length > 2) {
    fail("arguments must be a short array");
}

const context = vm.createContext(Object.create(null), { codeGeneration: { strings: false, wasm: false } });
const script = new vm.Script(snippet + "\n;" + functionName + ".apply(null, " + JSON.stringify(callArguments) + ")", { filename: "snippet.js" });
const result = script.runInContext(context, { timeout: 2000 });
if (typeof result !== "string") {
    fail("snippet did not return a string");
}
process.stdout.write(JSON.stringify(result));
