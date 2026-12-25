// Tests for CameraGrid.js, the camera grid's shape (#59). Run: node tests/camera-grid.test.js
"use strict"
const assert = require("assert")
const fs = require("fs")
const path = require("path")
const vm = require("vm")

const source = fs.readFileSync(path.join(__dirname, "..", "CameraGrid.js"), "utf8").replace(/^\.pragma library\s*$/m, "")
const Grid = {}
vm.runInNewContext(source, Grid)

const prefs = { 2: 232, 3: 196, 4: 172, 5: 150 }
const gap = 8
// Room for the grid in the panel: a small laptop screen and a large monitor, after the
// bar, margins and the panel's other sections.
const small = { w: 1300, h: 330 }
const large = { w: 2500, h: 1100 }
const cols = (n, s) => Grid.columns(n, s.w, s.h, prefs, gap)

// Few cameras keep today's shape everywhere.
assert.strictEqual(cols(1, small), 2)
assert.strictEqual(cols(4, small), 2)
assert.strictEqual(cols(4, large), 2)
// Nine: 3x3 (346 px) on a large monitor; too tall for the small screen, where 4 columns
// (3 rows, 307 px) fit.
assert.strictEqual(cols(9, large), 3)
assert.strictEqual(cols(9, small), 4)
// Sixteen: a large monitor still has room for 3 columns of larger tiles (700 px); the
// small screen gets the widest grid and scrolls.
assert.strictEqual(cols(16, large), 3)
assert.strictEqual(cols(16, small), 5)
// Thirty: 4 columns fit the large monitor (832 px); 5 and scrolling on the small one.
assert.strictEqual(cols(30, large), 4)
assert.strictEqual(cols(30, small), 5)
// Sixty-four: the widest grid everywhere, and the panel scrolls.
assert.strictEqual(cols(64, small), 5)
assert.strictEqual(cols(64, large), 5)

// Never more columns than cameras, however little height there is.
assert.strictEqual(Grid.columns(5, 2000, 50, prefs, gap), 5)
assert.strictEqual(Grid.columns(3, 2000, 50, prefs, gap), 3)
assert.strictEqual(Grid.columns(2, 2000, 50, prefs, gap), 2)

// A narrow screen caps the columns at what fits its width.
const narrow = width4 => Grid.columns(30, width4, 300, prefs, gap)
assert.strictEqual(narrow(Grid.width(4, prefs, gap)), 4)
assert.strictEqual(narrow(Grid.width(4, prefs, gap) - 1), 3)
assert.strictEqual(narrow(500), 3)

// Unknown screen size: the old choice.
assert.strictEqual(Grid.columns(9, 0, 0, prefs, gap), 3)
assert.strictEqual(Grid.columns(2, undefined, 400, prefs, gap), 2)

// Geometry helpers.
assert.strictEqual(Grid.width(3, prefs, gap), 3 * 196 + 2 * 8)
assert.strictEqual(Grid.height(9, 3, 196, gap), 3 * 110 + 2 * 8)
assert.strictEqual(Grid.height(0, 3, 196, gap), 0)
assert.strictEqual(Grid.height(10, 3, 196, gap), 4 * 110 + 3 * 8)

console.log("camera-grid: ok")
