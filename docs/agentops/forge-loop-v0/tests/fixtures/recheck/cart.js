'use strict';

function count(items) {
  return items.length;
}

function total(items) {
  return items.reduce((sum, item) => sum + item.price * item.qty, 0);
}

function label(items) {
  return items.length === 0 ? 'empty' : `${items.length} items`;
}

function isEmpty(items) {
  return items.length === 0;
}

module.exports = { count, total, label, isEmpty };
