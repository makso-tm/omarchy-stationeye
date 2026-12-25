.pragma library
// Which camera tiles are in view (#60). Plain functions so tests/shown-tiles.test.js can
// run them in node.

// Indices of the tiles of a `columns`-wide grid starting at gridY that overlap the
// visible range [top, bottom) of the panel's content.
function indices(count, columns, gridY, tileHeight, gap, top, bottom) {
  var out = []
  if (columns <= 0 || tileHeight <= 0 || bottom <= top) return out
  for (var i = 0; i < count; i++) {
    var y = gridY + Math.floor(i / columns) * (tileHeight + gap)
    if (y + tileHeight > top && y < bottom) out.push(i)
  }
  return out
}
