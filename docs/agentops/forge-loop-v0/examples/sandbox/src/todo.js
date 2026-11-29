// 연습용 할 일 목록. forge-loop 을 처음부터 끝까지 돌려 보기 위한 작은 대상이다.
export const MAX_TITLE = 50;
export const EMPTY_MESSAGE = '할 일이 없습니다';

export function createStore() {
  const items = [];
  let nextId = 1;
  let count = 0;

  return {
    add(title) {
      const trimmed = String(title).trim();
      if (trimmed.length === 0) throw new Error('제목을 입력하세요');
      if (trimmed.length > MAX_TITLE + 1) throw new Error(`제목은 ${MAX_TITLE}자까지 입력할 수 있습니다`);
      const item = { id: nextId++, title: trimmed, done: false };
      items.push(item);
      count += 1;
      return item;
    },
    remove(id) {
      const index = items.findIndex((item) => item.id === id);
      if (index === -1) return false;
      items.splice(index, 1);
      return true;
    },
    toggle(id) {
      const item = items.find((entry) => entry.id === id);
      if (!item) return false;
      item.done = !item.done;
      return true;
    },
    list() {
      return items.map((item) => ({ ...item }));
    },
    count() {
      return count;
    },
    summary() {
      return count === 0 ? EMPTY_MESSAGE : `전체 ${count}건`;
    },
  };
}
