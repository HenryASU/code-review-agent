# ideas-free — 모델 없이 "탄탄하게 돌아가는지" 확인해 본 아이디어들

> 작성: 2026-11-03 · 근거 문서: `crfix_validation_runbook_rev2.pdf`, `crfix — Prototype Status vs. Team Proposals.pdf`
> 원칙(런북 가이드라인): **모델 호출 없음, API 키 없음**, crfix 도구를 Claude Code로 대신 돌리지 않음, 서브셋 10개 안에서만 실행, 원본 결과는 `validation/results/`에 저장.

## 한눈에 보기

| # | 아이디어 | 왜 필요한가 | 결과 | 상태 |
| --- | --- | --- | --- | --- |
| A | 결정론적 체크를 **실제 사람이 승인한 수정**으로 보정 | 체크는 에이전트 루프 *안에서* 돌아갑니다. 정답을 거부하면 모델이 정답에서 멀어지도록 밀립니다. | 정답 10/10 통과(잘못 거부 0건). 나쁜 수정은 16/16 차단 | ✅ 통과 |
| B | `crfix eval` 하네스를 **가짜 모델로 끝까지** 돌려 보기 | 실제 eval은 돈이 듭니다. 채점기나 ablation 배선이 틀려 있으면 그 돈이 그대로 낭비됩니다. | 시나리오 4종 × 변형 4개, 모두 예상한 라벨 | ✅ 통과 (영구 테스트로 고정) |
| C | **재현성**: 같은 입력이면 같은 출력인가 | 같은 인스턴스인데 프롬프트가 매번 달라지면 결과 비교(2×2 그리드)를 믿을 수 없습니다. | 비결정성 1건 발견 → 수정 후 동일 | 🔧 버그 찾아서 고침 |
| D | `LOCALITY_RADIUS`(40줄)가 적절한가 | 너무 좁으면 정답을 거부하고, 너무 넓으면 엉뚱한 곳을 고친 수정을 놓칩니다. | 실제 수정 10개 모두 **코멘트 줄 자체**를 수정(거리 0) | ✅ 현재 값 유지 |

테스트: **71개 모두 통과** (`.venv/bin/pytest -q`). 이번에 추가한 테스트는 `tests/test_eval_harness.py`, 그리고 `tests/test_repomap.py`의 순서 결정성 테스트입니다.

---

## A. 결정론적 체크 보정 — "정답은 통과, 나쁜 수정은 차단"

**한 일.** 런북 Step 6은 Judge를 "정답이 알려진 케이스"로 보정하라고 합니다. 같은 방법을 그 아래 계층인 `checks.run_checks`에 모델 없이 먼저 적용했습니다.
- **정답 (known-good):** 서브셋 10개 각각에서, 리뷰가 달린 커밋의 해당 파일 → 머지된 커밋의 같은 파일. 사람이 실제로 리뷰를 반영한 수정입니다.
- **나쁜 수정 1 (far_edit):** 같은 파일에서 코멘트로부터 50줄 이상 떨어진 곳을 고친 편집 → `addresses_commented_code`에서 걸려야 합니다.
- **나쁜 수정 2 (number_bump):** 코멘트 근처의 숫자 하나만 +1 한 편집 → `not_just_a_limit_bump`에서 걸려야 합니다.
- intent는 중립값(`fix_bug`, must_* 없음)을 썼습니다. must_* 항목은 Intent 단계, 즉 모델이 만들어 주는 것이기 때문입니다.

**실행.**
```bash
.venv/bin/python validation/check_calibration.py <stage4.jsonl> validation/results/step3_subset.json <checkout 폴더>
```

**결과** (`validation/results/idea_a_check_calibration.jsonl`)

| 인스턴스 | 정답 수정 | far_edit | number_bump |
| --- | --- | --- | --- |
| sympy-19913 | ✅ 통과 | ✅ 차단 | ✅ 차단 |
| manim-509 | ✅ 통과 | ✅ 차단 | ✅ 차단 |
| ansible-59946 | ✅ 통과 | ✅ 차단 | – (근처에 숫자 없음) |
| networkx-7159 | ✅ 통과 | ✅ 차단 | ✅ 차단 |
| netbox-10171 | ✅ 통과 | ✅ 차단 | – |
| vision-4457 | ✅ 통과 | ✅ 차단 | ✅ 차단 |
| pandas-23480 | ✅ 통과 | ✅ 차단 | ✅ 차단 |
| mlflow-1658 | ✅ 통과 | ✅ 차단 | – |
| telegram-3514 | ✅ 통과 | – (파일이 짧음) | ✅ 차단 |
| numpy-12123 | ✅ 통과 | ✅ 차단 | ✅ 차단 |
| **합계** | **10/10 통과** | **9/9 차단** | **7/7 차단** |

**도중에 배운 것.** 첫 실행에서는 나쁜 수정 4개가 노린 체크가 아니라 `edits_apply`("old 텍스트가 여러 번 나옴")에서 걸렸습니다. 체크가 아니라 *제가 만든 생성기*의 버그였기 때문에, 고유한 줄 범위를 고르도록 고치고 다시 돌렸습니다. 지금은 나쁜 수정 16개 전부가 **노린 바로 그 체크**에서 걸립니다.

**한계.** 표본이 10개입니다. 또 must_introduce/must_remove 체크는 Intent 단계 출력에 달려 있어서 여기서는 검증하지 못했습니다. 그 부분은 런북 Step 4 이후에 확인해야 합니다.

## B. eval 하네스 드라이런 — "돈 쓰기 전에 채점기부터 검증"

**한 일.** 진짜 Resolver, 진짜 체크, 진짜 채점기를 그대로 두고 모델 자리만 행동이 정해진 가짜로 바꿔서 `run_eval`을 모든 ablation 변형으로 돌렸습니다.
- `oracle`: 프로젝트가 선호하는 정답을 제출합니다.
- `symptom`: `max_length`만 올립니다(shop 케이스).
- `drifter`: 요청과 무관한 `G = Float(...)`을 고칩니다(physics 케이스).
- `crasher`: 예상하지 못한 예외를 냅니다.

**실행.** `.venv/bin/python validation/eval_dryrun.py`

**결과** (`validation/results/idea_b_eval_dryrun.txt`)
```
model     case                       full          no_history    no_repo_map   baseline
oracle    physics-trigsimp           resolved      resolved      resolved      resolved
oracle    shop-payload-truncation    resolved      resolved      resolved      resolved
symptom   shop-payload-truncation    blocked       blocked       blocked       symptom_patch
drifter   physics-trigsimp           blocked       blocked       blocked       intent_drift
crasher   (both cases)               error         error         error         error
```
(해당 케이스에 쓸 가짜 시나리오가 없는 조합은 `n/a`로 표시되며, 위 표에서는 뺐습니다.)

**읽는 법.**
- **정답은 모든 변형에서 resolved입니다.** 채점기와 배선이 정상입니다.
- **증상 패치와 의도 이탈은 intent 단계가 켜진 변형에서 루프 안에서 차단됩니다(`blocked`).** baseline(모든 단계 끔)에서는 그대로 통과하지만, 채점기가 `symptom_patch` / `intent_drift`라는 정확한 이름을 붙입니다. 프로젝트가 주장하는 그림(PDF의 두 가지 실패 유형)이 하네스에서 그대로 재현됩니다.
- **crasher는 error 행으로 기록되고, 나머지 실행은 계속됩니다.**

**중요한 시사점.** 차단을 만드는 것은 *Intent 단계가 must_introduce를 뽑아 주는 것*입니다. 따라서 실제 모델로 Intent가 이것을 놓치면 이 방어선도 사라집니다. **런북 Step 4(Intent 단독 검증)가 왜 먼저인지**를 숫자로 보여 주는 결과입니다.

**고정.** `tests/test_eval_harness.py`가 이 표를 검사하므로, 앞으로 채점기나 배선이 깨지면 `pytest`가 바로 실패합니다.

## C. 재현성 — "같은 입력, 같은 출력"

**한 일.** 서브셋 선정, 그라운딩, A의 보정, B의 드라이런을 모두 처음부터 다시 돌려 기존 결과와 비교했습니다. 시간 측정 필드는 비교에서 뺐습니다.

**결과.**

| 단계 | 결과 |
| --- | --- |
| 서브셋 선정 (`select_subset.py`) | ✅ 바이트 단위로 동일 |
| 체크 보정 (A) | ✅ 동일 |
| eval 드라이런 (B) | ✅ 동일 |
| 그라운딩 (`ground_subset.py`) | ❌ → 🔧 → ✅ (아래 참고) |

**찾은 것 2가지.**
1. **커밋돼 있던 결과 파일이 낡았습니다.** 집계 방식을 고치기 전에 만든 파일이라 `external_symbols` 숫자가 0으로 남아 있었습니다. 다시 생성했습니다.
2. **진짜 비결정성이 있었습니다.** numpy-12123에서 Jedi가 `stacklevel` 후보 2개를 **실행마다 다른 순서로** 돌려줬습니다(3번 중 1번 다름).
   - **왜 문제인가:** 같은 인스턴스인데 프롬프트 텍스트가 달라집니다. 게다가 references를 12개로 자르기 전에 순서가 흔들리면 *어떤 12개가 남는지*도 바뀔 수 있습니다. 런북 Step 8의 2×2 비교는 "한 칸씩 한 변수만 다르다"가 전제인데, 이 전제가 깨집니다.
   - **수정:** Jedi 결과(`goto` 후보, references, 프로젝트 검색)를 위치 기준으로 정렬한 뒤에 자릅니다.
   - **확인:** 수정 후 3번 연속 실행한 결과가 같은 해시(`d255f245…`)였습니다. 간헐적인 현상이라 3회 실행만으로는 증명이 약하므로, 순서를 일부러 뒤집어도 결과가 같은지 보는 테스트(`test_jedi_result_order_is_deterministic`)를 추가했습니다. 이 테스트는 수정 전 코드에서는 실패합니다.

## D. LOCALITY_RADIUS 점검

**한 일.** A에서 정답 수정이 코멘트 줄로부터 몇 줄 떨어져 있는지 측정했습니다.

**결과.**
- **가장 가까운 변경:** 10개 모두 **0줄**. 즉 코멘트가 달린 줄을 직접 고쳤습니다.
- **가장 먼 변경:** 대부분 0~6줄입니다. 예외는 vision-4457 하나(268줄)로, 같은 docstring 수정을 세 클래스(AutoAugment, RandAugment, TrivialAugmentWide)에 똑같이 적용한 경우입니다. 실제 diff로 확인했습니다. 체크는 "수정 중 한 곳이라도 가까우면 통과"라서 문제없습니다.

**결론.** 현재 40줄은 정답을 하나도 거부하지 않았고, 멀리 떨어진 나쁜 편집(50줄 이상)은 모두 잡았습니다. 10개 표본으로는 바꿀 근거가 없으므로 **유지**합니다.

---

## 이번에 바뀐 코드

- **`crfix/repomap/jedi_index.py`:** Jedi 결과를 결정적인 순서로 정렬합니다(C).
- **`validation/check_calibration.py`, `validation/eval_dryrun.py`:** 새로 만든 실험 스크립트이며, 위 명령으로 다시 돌릴 수 있습니다.
- **`tests/test_eval_harness.py`:** 새 파일입니다. `tests/test_repomap.py`에는 순서 결정성 테스트를 추가했습니다.
- **`validation/results/`:** `idea_a_*`와 `idea_b_*`를 추가했고, `step4prep_grounding.jsonl`은 다시 생성했습니다.

## 다음에 해 볼 만한 것 (여전히 모델 없이)

- **SCIP 실제 출력 검증:** 이 세션에서는 외부 도구 설치가 막혀 있어서 로컬에서 해야 합니다. 같은 서브셋으로 Jedi와 SCIP 결과를 나란히 비교하면 됩니다.
- **`--test-cmd`를 c-CRAB 이미지 안에서 실행:** Docker pull이 되는 환경이 필요합니다(런북 Step 1).
- **Judge 보정 세트(Step 6) 미리 만들기:** A의 정답 10개와 나쁜 수정 16개를 그대로 Judge 입력으로 쓸 수 있습니다. 실행은 API 키 결정 이후입니다.
