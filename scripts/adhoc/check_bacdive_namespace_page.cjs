// Read the Sphinx-built resolver and exercise actual URL fragments from stdin; emit counts and asset hash (#2002).
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const crypto = require("node:crypto");
const assert = require("node:assert/strict");

const directory = process.argv[2];
const html = fs.readFileSync(path.join(directory, "index.html"), "utf8");
assert.equal(html.split('id="bacdive-material-label-result"').length, 2);
assert.equal(html.split('src="_static/bacdive-material-label.js"').length, 2);
const source = fs.readFileSync(path.join(directory, "_static/bacdive-material-label.js"));
const maintained = fs.readFileSync(path.join(__dirname, "../../docs/_static/bacdive-material-label.js"));
assert.ok(source.equals(maintained), "The built script differs from the maintained resolver");
const output = {scrollIntoView() {}};
const location = {hash: ""};
let onChange;
const window = {location, addEventListener(name, handler) {
    assert.equal(name, "hashchange");
    onChange = handler;
}};
const document = {getElementById(id) {
    assert.equal(id, "bacdive-material-label-result");
    return output;
}};
vm.runInNewContext(source.toString("utf8"), {window, document});
assert.equal(output.hidden, true);

const cases = JSON.parse(fs.readFileSync(0, "utf8"));
for (const [iri, label] of cases) {
    location.hash = new URL(iri).hash;
    onChange();
    assert.equal(output.hidden, false);
    assert.equal(output.textContent, "BacDive material source spelling: " + label);
}
for (const local of ["%FF", "%", "%2f", "%61", "+", ""]) {
    location.hash = "#bacdive.material-label:" + local;
    onChange();
    assert.equal(output.textContent, "Invalid BacDive material-label identifier.");
}
location.hash = "#bacdive:123";
onChange();
assert.equal(output.hidden, true);
assert.equal(output.textContent, "");
process.stdout.write(JSON.stringify({
    checked_fragments: cases.length,
    built_resolver_sha256: crypto.createHash("sha256").update(source).digest("hex"),
    invalid_fragments_refused: 6
}));
