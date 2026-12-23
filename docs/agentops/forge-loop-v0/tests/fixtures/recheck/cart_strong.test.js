'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { count, total, label, isEmpty } = require('./cart.js');

const items = [
  { price: 1.5, qty: 2 },
  { price: 4, qty: 1 },
];

test('count', () => {
  assert.strictEqual(count(items), 2);
});

test('total', () => {
  assert.equal(total(items), 7, 'total is price * qty, summed');
});

test('label', () => {
  assert.strictEqual(label(items), '2 items');
});

test('isEmpty', () => {
  assert.strictEqual(isEmpty(items), false);
  // assert.strictEqual(isEmpty([]), true);
});
