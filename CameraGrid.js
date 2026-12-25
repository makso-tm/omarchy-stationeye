.pragma library
// The camera grid's shape. Plain functions so tests/camera-grid.test.js can run them in node.
//
// prefs maps a column count (2 to 5) to its tile width, already scaled by the shell:
// fewer, larger tiles when they fit, more and smaller ones when there are many cameras.

var MIN_COLUMNS = 2
var MAX_COLUMNS = 5

// The grid's width with this many columns at their preferred tile width.
function width(columns, prefs, gap) {
  return columns * prefs[columns] + (columns - 1) * gap
}

// The grid's height for `count` cameras: 16:9 tiles of the given width.
function height(count, columns, tileWidth, gap) {
  if (count <= 0) return 0
  var rows = Math.ceil(count / columns)
  return rows * Math.round(tileWidth * 9 / 16) + (rows - 1) * gap
}

// How many columns to show (#59). Starts where the panel always started (2, or 3 above
// four cameras) and adds columns while the grid is too tall for maxHeight and a wider
// one still fits maxWidth, never more columns than cameras. When even the widest grid
// that fits is too tall, it is used and the panel scrolls. A size of 0 means unknown.
function columns(count, maxWidth, maxHeight, prefs, gap) {
  var base = count > 4 ? 3 : MIN_COLUMNS
  if (!(maxWidth > 0) || !(maxHeight > 0)) return base
  var best = base
  for (var c = base; c <= MAX_COLUMNS; c++) {
    if (c > base && (c > count || width(c, prefs, gap) > maxWidth)) break
    best = c
    var tile = Math.min(prefs[c], (maxWidth - (c - 1) * gap) / c)
    if (height(count, c, tile, gap) <= maxHeight) return c
  }
  return best
}
