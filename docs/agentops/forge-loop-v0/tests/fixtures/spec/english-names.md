# W-20260102-order-total
- goal: 주문 합계가 할인 뒤 금액으로 보인다
- source: https://example.test/issue/34 (2026-01-02 확인)
- input: 결함
- grade: 1
- grade_reason: 계산식만 바뀐다
- lane: 목표
- engine: goal
- version: v2
- approval: 김하나 · 2026-01-02

## Acceptance
| judge | basis | check | original | ID |
|---|---|---|---|---|
| machine | docs/order.md#L5 | 합계 = 단가 × 수량 − 할인 | "할인을 뺀 값을 보인다" | AC-1 |

## Test cases
| ID | covers | text | type | kind | run | when | row |
|---|---|---|---|---|---|---|---|
| TC-1 | AC-1 | 1000원 2개에 할인 300원 → 1700원 | 계산 | unit | `python3 -m unittest` | impl, pr | new |

## Questions
| ID | blocking | question | answer | answered_by |
|---|---|---|---|---|
| Q1 | no | 할인이 합계보다 크면 0원인가 | 0원이다 | 김하나 2026-01-02 |

## Constraints
- 통화 표시는 바꾸지 않는다

## Unverified
- 없음

## Phases
- 없음
