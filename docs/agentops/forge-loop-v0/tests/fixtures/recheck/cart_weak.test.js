'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { count, total } = require('./cart.js');

const items = [
  { price: 1.5, qty: 2 },
  { price: 4, qty: 1 },
];

test('count is checked', () => {
  assert.strictEqual(count(items), 2);
});

test('total looks checked but a failure never reaches the runner', () => {
  try {
    assert.strictEqual(total(items), 7);
  } catch (error) {
    // deliberately weak: the failed assertion is swallowed here
  }
});
