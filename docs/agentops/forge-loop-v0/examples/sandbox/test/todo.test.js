import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createStore } from '../src/todo.js';

test('항목을 추가하면 목록에 보인다', () => {
  const store = createStore();
  store.add('우유 사기');
  assert.equal(store.list().length, 1);
  assert.equal(store.list()[0].title, '우유 사기');
});

test('빈 제목은 거부한다', () => {
  const store = createStore();
  assert.throws(() => store.add('   '));
});

test('완료 표시를 바꿀 수 있다', () => {
  const store = createStore();
  const item = store.add('빨래');
  store.toggle(item.id);
  assert.equal(store.list()[0].done, true);
});
