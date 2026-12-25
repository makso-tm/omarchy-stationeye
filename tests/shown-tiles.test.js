// Tests for ShownTiles.js, which tiles the panel shows (#60). Run: node tests/shown-tiles.test.js
"use strict"
const assert = require("assert")
const fs = require("fs")
const path = require("path")
const vm = require("vm")

const source = fs.readFileSync(path.join(__dirname, "..", "ShownTiles.js"), "utf8").replace(/^\.pragma library\s*$/m, "")
const Shown = {}
vm.runInNewContext(source, Shown)
const list = (a) => JSON.stringify(a)

// 9 cameras, 3 columns, tiles 110 high with 8 between, grid 200 below the panel's top.
const at = (top, bottom) => Shown.indices(9, 3, 200, 110, 8, top, bottom)
assert.strictEqual(list(at(0, 1000)), list([0, 1, 2, 3, 4, 5, 6, 7, 8]))   // all in view
assert.strictEqual(list(at(0, 300)), list([0, 1, 2]))                       // first row only
assert.strictEqual(list(at(0, 200)), list([]))                              // grid below the view
assert.strictEqual(list(at(330, 420)), list([3, 4, 5]))                     // scrolled: second row
assert.strictEqual(list(at(310, 318)), list([]))                            // only the gap between rows
assert.strictEqual(list(at(310, 319)), list([3, 4, 5]))                     // the next row's first pixel
// A partly visible last row counts.
assert.strictEqual(list(Shown.indices(10, 3, 0, 100, 0, 250, 310)), list([6, 7, 8, 9]))
// Nothing to show.
assert.strictEqual(list(Shown.indices(0, 3, 0, 100, 0, 0, 500)), list([]))
assert.strictEqual(list(Shown.indices(5, 3, 0, 100, 0, 100, 100)), list([]))
assert.strictEqual(list(Shown.indices(5, 0, 0, 100, 0, 0, 500)), list([]))

console.log("shown-tiles: ok")
