# PRD: Pathfinder 바우처 출장비 정산 사전 점검 + 담당자 보조 에이전트

> 품질경영 텀프로젝트 (POSTECH 산업경영공학과, 박선영)
> 이 문서는 Claude Code가 저장소를 처음부터 만들 때 기준으로 삼는 문서다. 저장소 루트에 두고 `CLAUDE.md`로 쓰거나, `CLAUDE.md`에 `@PRD.md` 한 줄로 연결한다.

---

## 0. Claude Code 작업 규칙

- 작업 전에 이 문서 전체를 읽는다. 규칙, 결함 코드, 판정 기준을 바꿔야 할 것 같으면 코드를 고치기 전에 먼저 묻는다.
- **금액, 날짜, 환율, 박수, 한도는 모두 코드(도구)로 계산한다.** LLM은 숫자를 만들지 않는다. LLM은 내역을 분류하고, 결함 코드를 고르고, 근거 조항을 인용하고, 안내 문구를 쓴다. 인정 금액은 시스템이 결함 코드에 따라 계산한다.
- 반올림은 원 단위 사사오입(`Decimal` + `ROUND_HALF_UP`)이다. 파이썬 `round()`(은행가 반올림)는 쓰지 않는다. 정답 xlsx는 Excel `ROUND`로 만들었다.
- 데이터는 합성 데이터만 쓴다. 실제 학생 정산 서류는 저장소에 넣지 않고 Langfuse 클라우드로도 보내지 않는다.
- 마일스톤마다 `pytest`와 `python -m eval.run_eval --mode rules`를 돌리고, 결과 숫자를 커밋 메시지나 `eval/reports/`에 남긴다.
- `.env`는 커밋하지 않는다. `.env.example`만 둔다.
- 사용자에게 보이는 문구(학생 안내, 담당자 요약, 개선안 보고서)는 한국어, 존댓말로 쓴다. 보고서 문서에는 표와 원문자(①②)를 쓰지 않고, 소제목은 내용이 있는 것만 둔다.
- 강의 코드(패스트캠퍼스 Part 4·5)의 클래스 이름과 구조를 최대한 그대로 따른다. 어떤 강의 패턴을 썼는지 각 모듈 docstring 첫 줄에 적는다. 예: `"""lec04_01 BaseAgent 패턴: Think→Act→Observe 루프."""`

---

## 1. 한 줄 요약과 평가 기준

학생이 Pathfinder 바우처 정산을 신청하기 전에 서류를 점검해 1차 통과율을 높이고, 담당자에게는 판정 초안과 근거를 주어 검토 시간과 잘못된 승인을 줄이는 에이전트.

교수님 피드백이 평가 기준이다.

> "AI Agent를 얼마나 잘 만들었는가?"가 아니라, "AI Agent를 통해 품질관리를 얼마나 더 잘할 수 있게 되었는가?"가 중요하다.

프레이밍(2026-12-14 중간 점검 피드백): 이 프로젝트는 자동화 에이전트가 아니라 **학생 지원 행정 서비스의 품질 개선**이다. 정정(다시 하는 것)을 서비스의 결함으로 보고, 고객(학생)의 불만('느리다', '여러 번 다시 낸다')에서 품질 지표를 정의한 뒤 정량 목표(빠르게: 정정 횟수·리드타임, 정확하게: 잘못된 승인·금액 오차, 담당자 공수)를 세우고, 에이전트가 그 지표를 얼마나 개선하는지 검증한다. 검증된 결과(테스트셋 측정)와 가정 기반 기대효과(시뮬레이션)는 항상 구분해 쓴다. 테스트셋의 결함 분포는 설계한 것이므로 '발견'의 근거로 쓰지 않고, 발견은 인터뷰·담당자 자료에 둔다.

그래서 이 프로젝트의 산출물은 에이전트 자체보다 아래 네 가지 분석이다.

- 정산 **신청 품질**과 **검토 품질**을 나눠서 정의하고 측정한다.
- 잘못된 승인, 잘못된 정정요청, 재작업(정정)이 만드는 **품질 손실**을 정의하고 숫자로 계산한다.
- **검증자(verifier)가 품질 손실을 얼마나 줄이는지** 조건별로 비교한다.
- 결함 데이터로 **프로세스 개선안**(양식, 안내 시점, 규칙)을 낸다.

---

## 2. 배경과 사용자

### 프로세스 (학생지원팀 인터뷰, 2026-12)

Pathfinder는 학부생의 해외·국내 학회 참가 등을 지원하는 바우처다. 학생은 활동 전에 활동계획서(소요예산 포함)를 내고, 활동 후 활동보고서(소요비용 표)를 내며, POVIS 정산 신청 탭에 영수증 파일을 따로 제출한다. 담당자는 보고서 소요비용 표와 영수증 파일을 대조해 승인하거나 정정을 요청한다.

- 검토 시간: 건당 약 30분
- 정정 횟수: 건당 1~2회. 정정 1회 = 담당자가 메일 작성 → 학생이 읽고 수정 → 재제출 → 담당자 재검토. 학생 회신 시간은 편차가 크다.
- 가장 어려운 판단: 개인 일정과 학회 일정의 구분(숙박 기간)
- 가장 흔한 오류: 해외 식비 청구
- 번거로운 일: 영수증마다 결제일 환율을 찾는 것
- 300만 원을 넘는 신청은 거의 없다. 인턴십 등 일정 변경 시 사유서가 필요하다. 중복 영수증은 제외한다.
- POVIS 입력 화면에서 항목 선택을 제한하는 것이 1차 실수 방지 장치(poka-yoke)다. 하지만 보고서 양식에는 식비·현지교통비 칸이, 계획서 양식에는 기타 칸이 있어서 미지원 항목이 계속 들어온다. 양식 자체가 결함의 원인 중 하나다.

### 사용자

- 학생(신청자): 제출 전 사전 점검을 받고 무엇을 고쳐야 하는지 안내받는다.
- 학생지원팀 담당자(검토자): 판정 초안, 근거 조항, 계산 내역을 보고 승인·수정·반려를 결정한다. 최종 결정은 항상 사람이 한다.
- 운영자(학생지원팀, 장기적으로 AIR센터): 결함 파레토와 1차 통과율 추이를 보고 양식과 안내를 개선한다.

### 이 프로젝트가 하지 않는 것

- 실제 송금이나 POVIS 승인 처리를 자동으로 하지 않는다.
- 실제 학생 서류를 학습하거나 외부로 보내지 않는다.
- 규칙이 없는 경우를 임의로 판단하지 않는다(D6 → 담당자확인).

---

## 3. 정산 규칙 (Pathfinder)

규칙은 `config/rules.yaml` 한 곳에만 둔다. 조항 ID는 판정 근거 인용에 쓴다.

- **PF-R1 지원 항목**: 참가비, 항공료, 숙박비, 보험료, 국내 교통비. 식비, 해외 현지교통비, 비자 수수료, 기타는 지원하지 않는다. 항목 판단은 칸 이름이 아니라 **내역**으로 한다. 예: '국내교통비' 칸에 적었지만 내역이 '뉴욕 지하철'이면 현지교통비다. 국내 출장이라도 도착지에서 탄 택시(공항-숙소 등)는 현지교통비로 지원하지 않는다(학생지원팀 확인). 국내 교통비는 포항과 출발지·학회 도시 사이 이동(KTX, 리무진, 공항철도 등)이다. 택시는 내역에 국내 지명(예: '제주공항-숙소 택시')이 있어도 현지교통비로 본다. 환불(음수 금액) 줄은 원래 항목(항공료, 참가비 등)으로 분류하고, 결함이 없으면 음수 금액 그대로 인정해 합계에서 뺀다.
- **PF-R2 한도**: 1회 최대 3,000,000원. 인정 소계가 한도를 넘으면 한도까지만 인정한다.
- **PF-R3 숙박 기간**: 학회 시작 전날 밤부터 마지막 날 밤까지. 인정 박수 = max(0, min(체크아웃, 종료일+1) − max(체크인, 시작일−1)). 초과 박이 있으면 숙박비 × 인정 박수 / 총 박수(원 단위 사사오입)만 인정한다. 학생이 이미 그 비례 금액만 신청했다면 결함이 아니다.
- **PF-R4 환율**: 결제일 매매기준율. 토·일 결제는 직전 금요일 환율. 원 단위 사사오입. JPY는 100엔 단위로 고시되므로 금액 × 환율 / 100. 환불은 환불일 기준으로 같은 방식으로 환산한다.
- **PF-R5 증빙**: 항목마다 영수증 또는 카드 내역이 있어야 한다. 일정 변경이 있으면 사유서가 있어야 한다.
- **PF-R6 중복**: 같은 영수증 번호는 한 번만 정산한다. 두 번째부터는 불인정.

정해지지 않은 경우(평일 공휴일 결제로 환율 고시가 없을 때, 2인 1실 숙박비 분담)는 규칙을 만들지 않고 담당자에게 넘긴다. 공휴일 목록은 `config/rules.yaml`의 `holidays`에 둔다(테스트셋 기준 2026-12-25 하나).

### 두 단계 흐름

- **계획서 단계 (심사 보조)**: 계획서 승인은 담당자의 심사다. 심사 기준은 공개되지 않으므로 에이전트는 승인 여부를 판정하지 않고, 담당자가 계획서를 읽기 전에 핵심을 파악하도록 돕는다(2026-12-13 결정).
  - 담당자용 요약: 학생(학과·학년), 활동명, 학회명·개최지·기간, 출국~귀국 일정, 목적, 소요예산 합계.
  - 확인 사항: 학회가 실제로 있는지와 계획서의 날짜·도시가 맞는지(학회 조회 도구, 날짜 비교는 코드), 출국~귀국 중 학회 외 일수(참고만, 정정 대상 아님), 학생 전공과 학회 분야의 관련성(LLM 의견, 참고용), 소요예산의 미지원 항목, 한도 초과 여부.
  - 담당자가 승인·반려·보류를 정한다(HITL). 승인했고 소요예산에 미지원 항목이 있으면 학생에게 보낼 정정 메일 초안을 쓰고, 담당자가 승인해야 발송한다.
- **정산 단계**: 보고서 소요비용 표와 정산 신청 탭의 영수증 파일을 읽고 항목별로 판정한다.
  - 정정요청: 학생 보완 메일 초안을 쓰고 담당자가 승인해야 발송한다(자동 발송하지 않는다, 2026-12-13 결정). 재제출이 들어오면 다시 점검하고 지난번 지적사항이 고쳐졌는지 함께 보여 준다.
  - 승인 초안: 담당자에게 최종 환급 보고(항목별 내역, 결제일, 통화·금액, 적용 환율, 원화, 증빙, 인정액, 최종 환급액 원 단위)를 올리고, 담당자가 확정하면 학생에게 정산 완료와 입금 예정 금액을 알리는 메일 초안을 쓴다.
  - 메일은 실제로 보내지 않고 발송함(outbox)에 기록한다. 실제 발송과 POVIS 승인·송금은 범위 밖이다.

### 양식의 비목 칸 → 정산 항목 매핑

계획서 '7. 소요예산': 항공료→항공료, 교통비(국내)→국내교통비, 숙박비→숙박비, 여행자보험료→보험료, 참가등록비→참가비, 기타→기타(미지원, 내역으로 재분류).

보고서 '5. 소요비용': 항공료→항공료, 현지교통비→분류 필요(국내 구간이면 국내교통비, 해외 현지면 현지교통비), 숙박비→숙박비, 식비→식비(미지원), 여행자보험료→보험료, 참가등록비→참가비, 기타→내역으로 재분류.

국내 교통비 판별 키워드(도구 `classify_transport`): 포항, 인천공항, 김포, KTX, SRT, 리무진, 공항철도, 고속버스, 시외버스, 서울역, 부산, 제주공항. 키워드로 판별이 안 되면 LLM이 내역을 읽고 분류하고 근거를 남긴다.

---

## 4. 결함 코드와 판정

항목 단위 결함 코드. 한 항목에 여러 결함이 겹치면 아래 우선순위로 하나만 붙인다(정답 xlsx 수식과 같은 순서).

1. **D1 미포함 항목**: 분류 결과가 지원 항목이 아님 → 인정 0원
2. **D3 증빙 누락**: 증빙 첨부 N → 인정 0원
3. **D5 중복**: 같은 신청 안에서 같은 영수증 번호의 두 번째 이후 → 인정 0원
4. **D6 규칙 미정**: 환율 적용일이 공휴일이거나 비고에 '2인 1실' → 인정 0원(보류), 담당자확인
5. **D2 개인 일정 숙박**: 숙박 인정 박수 < 총 박수이고, 신청 금액 ≠ 비례 금액 → 비례 금액 인정
6. **D4 금액·환율 불일치**: 신청 원화 ≠ 결제일 환율로 계산한 원화 → 계산 금액 인정

신청건 단위 추가 규칙.

- 일정 변경 Y인데 사유서 첨부 N → D3 1건 추가
- 인정 소계 > 3,000,000원 → D5 1건 추가, 인정 총액 = 3,000,000원

판정.

- D6가 하나라도 있으면 **담당자확인**
- 결함이 없으면 **승인**
- 그 외는 **정정요청**

비대칭 원칙: 잘못된 승인(과지급, 소비자 위험에 해당하는 2종 오류)이 잘못된 정정요청(1종 오류)보다 손실이 크다. 애매하면 승인하지 않고 담당자확인으로 올린다. 검증자는 점수와 상관없이 "승인인데 코드 재계산 결과와 불일치"면 무조건 실패 처리한다(하드 실패). 또한 코드 검증(분류 지원 여부, 결함 코드, 판정 재계산)에서 불일치가 하나라도 있으면 점수와 상관없이 실패 처리해 재판정한다(2026-12-13 결정: 임계값 0.7만으로는 항목 하나가 틀린 판정이 0.8~0.9점으로 통과해 재판정이 일어나지 않았다. eval/reports/verifier_t0.7_* 와 verifier-strictcode_t0.7_* 비교).

코드 검증의 분류 기준은 비대칭이다(2026-12-13 결정). 규칙 분류는 칸 이름·키워드 기반이라 자유 서술 내역에서 틀리므로 기준값으로 믿지 않는다(자유 서술 세트에서 규칙 분류를 기준으로 삼은 검증자가 정확도를 36%→4%로 떨어뜨렸다, eval/reports/freetext_summary.md).
- LLM은 지원 항목, 규칙은 미지원으로 확실히 본 줄: 불일치로 재판정한다. 승인이면 하드 실패다(과지급 방지).
- LLM은 미지원, 규칙은 지원으로 본 줄: 재판정하지 않고 '분류 확인 필요'로 담당자에게 표시한다(정정요청은 어차피 담당자가 메일 발송 전에 본다).
- 결함 코드와 판정은 LLM이 고른 분류로 규칙 재계산한 값과 비교한다.

칸 가림 분류(2026-12-16 결정): 자유 서술 실패의 원인이 칸 이름 앵커링이어서, 칸 이름을 가리고 내역만 보는 LLM 분류 단계(`tools/blind_classify.py`)를 판정 전에 둔다. 결과는 `inspect_lines`에 함께 보여 주고, 검증자는 이 분류가 있는 줄(환불 줄 제외)에서는 규칙 분류 대신 이것을 분류 기준으로 삼아 지원 여부가 어긋나면 양방향 모두 재판정한다. 판정이 지원, 칸 가림이 미지원이고 승인이면 하드 실패다. 환불 줄과 칸 가림 분류가 없을 때는 위 규칙 기준을 그대로 쓴다. 정산 규칙과 결함 코드는 그대로다. `PF_BLIND=0`으로 끌 수 있다(비교 실험, 테스트).

---

## 5. 품질 정의와 손실 모델

### 신청 품질 (학생이 낸 서류의 품질)

- 1차 통과율 = 정정 없이 승인된 건 / 전체 건
- 건당 결함 수, 결함 코드별 빈도(파레토)
- 계획서 단계 안내 후 보고서 단계 D1 감소율(shift-left 효과)

### 검토 품질 (판정의 품질, 사람 또는 에이전트)

- 잘못된 승인: 정답이 정정요청·담당자확인인데 승인 (2종 오류)
- 잘못된 정정요청: 정답이 승인인데 정정요청 (1종 오류)
- 결함 코드 정확도(코드별 precision, recall)
- 금액 오차: 인정 금액의 정답 대비 절대 오차 합, 정확 일치율
- 근거 인용 정확도: 인용한 조항 ID가 결함 코드와 맞는 비율
- 담당자확인 비율(사람에게 넘긴 비율): 너무 높으면 자동화 효과가 없다

### 품질 손실

`config/loss.yaml`에 파라미터를 두고, 보고서에 가정값임을 밝힌다.

- 시간 손실 = 검토 시간 + 정정 횟수 × 담당자 정정 처리 시간(메일 작성·재검토). 이 에이전트는 담당자 업무를 돕는 도구이므로 학생 수정 시간은 손실에 넣지 않는다(2026-12-13 결정).
- 금액 손실 = 과지급액(잘못된 승인으로 더 나간 돈) + 과소지급액
- 기준선: 사람 검토 30분/건, 정정 1~2회/건 (학생지원팀 인터뷰)
- 잘못된 승인 1건의 손실은 과지급액 + 사후 환수 처리 시간으로 계산하고, 잘못된 정정요청 1건의 손실은 정정 1회 시간으로 계산한다.
- 고객 지표 리드타임(2026-12-15 결정): 학생이 느끼는 '느리다'를 재기 위해 제출부터 환급액 확정까지 걸린 일수를 따로 잰다. 리드타임 = 담당자 첫 검토 대기 + 정정 횟수 × (학생 재제출 대기 + 담당자 재검토). 학생 대기 시간이 들어가므로 품질 손실(담당자 시간·금액)과 섞지 않고 별도 지표로 보고한다. 파라미터는 `config/loss.yaml`의 `lead_time`(가정값).

```yaml
# config/loss.yaml (가정값, 인터뷰로 확인되면 갱신)
baseline_review_min: 30
staff_correction_min: 15     # 정정 메일 작성 + 재검토 (가정)
recovery_min: 60             # 잘못된 승인 사후 환수 처리 (가정)
agent_assisted_review_min: 10   # 에이전트 초안 확인 시 담당자 검토 시간 (가정, 측정 예정)
```

---

## 6. 입력과 데이터

### 테스트셋: `data/testset/Pathfinder_정산_테스트셋_100건.xlsx`

기본 60건 + 고난도 40건. 판정 정답: 승인 33, 정정요청 61, 담당자확인 6. 환율은 가상값이다(실제 고시 환율 아님). 정답 시트는 수식이므로 `openpyxl(data_only=True)`로 읽거나 LibreOffice로 재계산된 값을 읽는다.

- `신청건`: 신청ID, 활동구분(국내/해외), 활동명(가상), 국가, 도시, 학회 시작일, 학회 종료일, 출발일, 복귀일, 신청 총액(원), 타 기관 지원금(원, 사용하지 않음: 2026-12-13 결정으로 차감 규칙 없음), 세트(기본/고난도), 활동 유형, 일정 변경(Y/N), 사유서 첨부(Y/N/-)
- `신청항목`: 신청ID, 항목번호, 영수증번호, 신청 항목, 내역, 결제일, 통화, 결제 금액(결제 통화), 신청 원화금액(원), 증빙 첨부(Y/N), 체크인, 체크아웃, 비고
- `환율표`: 고시일, 통화, 단위(JPY=100), 매매기준율(원, 가상), 조회키
- `정답_항목`: 신청ID, 항목번호, 신청 항목, 지원 항목(Y/N), 환율 적용일, 적용 환율, 정답 원화(원), 숙박 총박수, 인정 박수, 중복, 인정 원화(원), 결함 코드, 안내 문구, 정답 항목(분류), 공휴일 여부
- `정답_신청건`: 신청ID, 설계 결함, 설계 메모, 신청 총액, 인정 소계, 인정 총액, D1~D5 개수, 결함 유형(계산), 판정(정답), 설계와 일치, D6, 세트, 설계 코드

`정답_항목`의 `정답 항목(분류)`와 `결함 코드`, `정답_신청건`의 `판정(정답)`과 `인정 총액`이 채점 기준이다.

### 실제 문서 형태 (데모용)

- 활동계획서·활동보고서: HWP(`hwp5html`로 표 추출) 또는 PDF(`pdfplumber`). 양식 원본은 `data/forms/`.
- 영수증 파일: 정산 신청 탭에 내는 파일. 데모에서는 xlsx/csv(테스트셋 `신청항목` 스키마와 같은 열)와 PDF 영수증(LLM으로 필드 추출) 두 가지를 지원한다.
- 보고서 소요비용 표 합계와 영수증 파일 합계를 대조한다(`cross_check_report`). 차이가 나면 접수 단계에서 학생에게 묻는다.

### 합성 문서 생성

`scripts/make_sample_docs.py`: 테스트셋 신청건 몇 개(예: PF-015, PF-016, PF-025)를 골라 보고서 PDF와 영수증 PDF를 만든다. 개인정보는 가상 이름만 쓴다.

---

## 7. 기능 범위

### MVP (진도 회의와 최종 발표까지)

- 정산 판정: 항목별 결함 코드, 인정 금액, 근거 조항, 학생 안내 문구, 신청건 판정
- 검증자: 코드 재계산 + LLM 루브릭 점수, 재판정 최대 2회, 그래도 실패하면 담당자확인
- 계획서 심사 보조: 담당자용 요약, 학회 실재·일정·전공 관련성 확인, 담당자 승인 후 미지원 항목 정정 메일 초안
- 접수 질의: 정보가 빠졌을 때 학생에게 선택지 질문(AskUserQuestion)
- 담당자 HITL: 계획서 승인, 모든 학생 메일 발송 전 승인, 담당자확인 건, 최종 환급액 확정
- 기록: SQLite에 판정, 담당자 결정, 실행 지표 저장. 과거 담당자 결정을 사례 메모리로 검색
- 평가: 100건 4개 조건 비교, 임계값 스윕, 오류 주입 테스트, 품질 손실 환산
- 리포트: 학생용 보완 요청서, 담당자용 요약, 결함 파레토 기반 프로세스 개선안 보고서

### 있으면 좋은 것

- FastAPI 엔드포인트(POVIS 연동을 가정한 형태)
- Streamlit 담당자 화면(대기열, 판정 근거, 승인/수정 버튼, 파레토, p-chart)
- vLLM 로컬 모델 옵션(교내 반출 불가 데이터 대비)
- 컨텍스트 압축(긴 영수증 묶음 대비)

---

## 8. 아키텍처

### 6개 층

1. **규칙·입력 층**: `rules.yaml`, 양식 파서, 영수증 파서, 테스트셋 로더
2. **도구 층**: 환율, 숙박 기간, 지원 항목·교통 분류, 중복(SQL), 규칙 검색, 사례 검색, 항목 조회, 판정 제출, 학생 질문. 모두 결정적 코드이며 LLM이 호출한다.
3. **에이전트 층**: 접수, 계획서 점검, 판정, 검증, 리포트
4. **오케스트레이터 층**: 단계 전환, 재판정 루프, HITL 중단과 재개
5. **HITL·메모리 층**: 담당자 결정 저장, 사례 메모리, 학생 질의 응답 저장
6. **관측·평가 층**: Langfuse 트레이싱, 비용·지연 기록, 평가 스크립트, 품질 손실 계산

### 처리 흐름

```
[계획서] → PlanReviewAgent: 학회 조회, 일정·예산 확인(코드), 전공 관련성 의견 → 담당자용 요약
   → HITL: 담당자 승인·반려·보류
   → 승인 + 미지원 항목 있음 → 정정 메일 초안 → HITL: 발송 승인 → outbox

[보고서 + 영수증 파일]
   → IntakeAgent: 파싱, 표-영수증 대조, 빠진 정보는 AskUserQuestion
   → JudgeAgent (ReAct): 도구로 계산·조회 → submit_decision(항목별 결함 코드, 조항, 안내)
   → 시스템이 결함 코드로 인정 금액·판정 계산
   → Verifier: score = 0.7 × 코드 검증 + 0.3 × LLM 루브릭
        통과(score ≥ 0.7, 하드 실패 없음, 코드 검증 불일치 없음) → Reporter
        실패 → 피드백과 함께 JudgeAgent 재판정 (최대 2회)
        2회 후에도 실패 → 담당자확인 (HITL)
   → D6 있음 → 담당자확인 (HITL)
   → 정정요청·담당자확인: 학생 보완 메일 초안 + 담당자 요약 → HITL(승인·수정·반려) → outbox → 재제출 대기
        재제출 → 처음부터 다시 점검, 지난번 지적사항 해결 여부 표시
   → 승인: 최종 환급 보고 → HITL(담당자 확정) → 완료 안내 메일(입금 예정 금액) → outbox
   → 담당자 결정은 staff_reviews 저장 → 사례 메모리
```

### 판정 에이전트 도구 (LLM에 노출)

- `inspect_lines(claim_id)`: 신청건과 항목 목록, 각 항목의 도구 계산 결과(환율 적용일, 적용 환율, 계산 원화, 숙박 총·인정 박수, 비례 금액, 중복 여부, 공휴일 여부, 교통 키워드 분류)를 한 번에 반환
- `search_rules(query)`: 조항 ID와 원문 반환. 규칙 텍스트는 프롬프트 캐시 대상
- `search_cases(query, item, defect)`: 과거 담당자 결정 사례 상위 k개
- `ask_user(question, options)`: 접수 단계 전용. HITL 중단을 일으킨다
- `submit_decision(lines=[{line_no, category, defect_code, clause_ids, message}], summary)`: 최종 제출. 금액 필드는 받지 않는다

내부 도구(에이전트 밖에서 코드가 직접 호출): `fx.to_krw`, `fx.apply_date`, `schedule.lodging_nights`, `checks.is_supported`, `checks.classify_transport`, `checks.duplicate_receipts`(SQL), `decision.compute_allowed`(결함 코드 → 인정 금액, 판정).

---

## 9. 패스트캠퍼스 강의 반영 (Part 4, Part 5)

과제 계획서("POVIS 연구비 및 출장비 정산 Agent 제작 계획")에서 밝힌 반영 계획을 모듈 단위로 구체화한 것이다. 강의 코드 원본은 `reference/`에 두고(커밋 여부는 선택) 우리 코드에서는 구조를 따라 새로 쓴다.

### Part 4

**Ch01 FastAPI (main.py, test.py)** → `src/pathfinder/api/main.py`
POVIS가 호출한다고 가정한 REST API로 감싼다. `POST /plans/check`, `POST /claims`(보고서+영수증 업로드), `GET /claims/{id}`, `POST /claims/{id}/hitl`(담당자 응답으로 재개), `GET /metrics/pareto`. `tests/test_api.py`는 강의의 test.py처럼 TestClient로 작성한다.

**Ch02 추천시스템 Agent (메모리, SQL 도구)** → `src/pathfinder/memory/`, `tools/dup_sql.py`, `tools/case_search.py`
강의의 `InMemorySaver`(대화 상태 체크포인트)와 `InMemoryStore`(네임스페이스별 장기 기억), `sqlite3` + SQL 조회 도구 패턴을 가져온다. 우리 구현은 영속성이 필요해 SQLite로 바꾼다.
- 단기 상태(체크포인트): 오케스트레이터 state를 `runs` 테이블에 JSON으로 저장해 HITL 중단 후 재개
- 장기 기억(Store): 네임스페이스 `("staff_decisions", 항목)`에 담당자 결정을 저장하고 `search_cases`로 검색
- SQL 도구: 같은 학생·같은 영수증 번호의 과거 청구를 SQL로 조회(신청 간 중복 확장 대비)

**Ch03 GraphRAG** → 사용하지 않는다. 규칙이 6개 조항 수준이라 그래프가 필요 없고, 연구비 규정 확장 시 재검토한다(이유를 보고서에 한 줄 적는다).

### Part 5

**Ch02 LLM 인프라**
- `lec02_01_litellm` (config.py, router.py의 `CustomRouter(Router)`, `acompletion`, `acompletion_with_response_model`, `init_router`, `max_fallbacks=2`) → `src/pathfinder/llm/router.py`, `config/models.yaml`. 모든 LLM 호출은 라우터를 거친다. 기본 gpt-4o-mini, 폴백 모델 지정.
- `lec02_02_langfuse` (`setup_langfuse`, `@observe`) → `src/pathfinder/llm/observability.py`. `LANGFUSE_PUBLIC_KEY`가 있을 때만 켠다. 합성 데이터만 보낸다.
- `lec02_03_vllm` → `config/models.yaml`에 `local/` 모델 항목과 README 안내. 실제 정산 서류는 교내 반출이 어려우므로 교내 GPU(AIR센터 Agent Hub) 배포 시나리오의 근거.
- `lec02_04_streamlit` (app.py) → `src/pathfinder/ui/app.py` 담당자 화면.

**Ch03 아키텍처** → 이 문서 8장의 6개 층 구조와 `docs/architecture.md`.

**Ch04 BaseAgent와 도구** → `src/pathfinder/core/`
- `lec04_01_base_agent`의 `BaseAgent(ABC, Generic[TState])`를 그대로 따른다. 생성은 `agent = await MyAgent.setup(state=..., tools=...)`, 실행은 `await agent.run()`. `run()`은 `@observe`이고 `_should_stop()` → `iteration_count += 1` → `_execute_single_step()` 루프. 훅: `_hook_pre_llm_call`, `_call_llm`, `_hook_post_llm_call`, `_hook_post_step`, `_execute_tool_calls`(병렬), `_tool_call`, `_find_tool_by_name`, `_build_tool_message`, `_append_message`. 반복 초과 시 `MaxIterationError`.
- `BaseAgentState(BaseModel)`: model, messages, iteration_count, `working_messages` 프로퍼티. 기본 model은 config에서 읽는다.
- `BaseTool(ABC, Generic[TState])`: name, description, parameters(JSON schema), `strict=True`, `async call()`, 추상 `_execute(state, **kwargs) -> ToolResult`, `_pre_execute_hook`/`_post_execute_hook`, `to_chat_completion_tool()`.
- `ToolResult(content: str, artifact: Any)`: content는 LLM이 읽는 요약, artifact에 계산 결과 객체를 담아 검증자와 리포트가 재사용한다.
- `lec04_02_tools`(fetch, search, schemas) 패턴 → `tools/`의 각 도구와 `tools/schemas.py`(pydantic 입력 스키마).
- 적용: IntakeAgent, JudgeAgent가 BaseAgent를 상속. 도구 5개(inspect_lines, search_rules, search_cases, ask_user, submit_decision).

**Ch05 평가자 루프** → `src/pathfinder/agents/verifier/`, `agents/reporter/`
- `lec05_01~03`(outliner, researcher, writer)의 agent.py / evaluator.py / prompts.py / schemas.py / state.py / tools.py 구성을 각 에이전트 폴더에 그대로 쓴다.
- `OutlineEvaluator(model).evaluate(...) -> EvaluationResult(passed, feedback)` 패턴 → `ClaimVerifier.evaluate(claim, decision) -> VerificationResult`. 실패 시 feedback을 판정 에이전트 메시지에 넣어 재판정.
- 리포트 에이전트도 평가자 루프를 쓴다(안내 문구가 결함 코드·금액과 맞는지, 공손한지).

**Ch06 오케스트레이터와 HITL** → `src/pathfinder/orchestrator/`, `core/hitl.py`
- `lec06_01_orchestrator`의 `OrchestratorAgent`(max_iterations=20) → `SettlementOrchestrator`. 단계 enum: `INTAKE → JUDGE → VERIFY → (REJUDGE) → REVIEW_HITL → REPORT → COMPLETE`.
- `lec06_02_hitl`의 `HITLData(mode="tool_result", tool_name, tool_call_id, payload, rejected)`와 `_resume_hitl()` → 담당자확인 건과 메일 발송 전 승인에서 중단. payload에는 판정 초안·근거·계산 내역을 담고, 담당자 응답(`{"action": "approve"|"edit"|"reject", "verdict", "comment", "line_overrides"}`)으로 덮어써서 tool message로 주입해 재개한다.

**Ch07 AskUserQuestion** → `tools/ask_user.py`
- `lec07_02_ask_user`의 `AskUserQuestionOption`, `AskUserQuestion`, `AskUserQuestionPayload`, `AskUserQuestionTool(BaseTool[ExtendedAgentState])`를 따른다.
- 예: 숙박 항목이 있는데 영수증이 없을 때 "숙박 영수증이 보이지 않습니다" → 선택지 `첨부하겠습니다 / 숙박하지 않았습니다 / 기타(직접 입력)`. 보고서 표 합계와 영수증 합계가 다를 때, 일정 변경 여부가 불분명할 때도 같은 방식.

**Ch08 품질·비용·컨텍스트**
- `lec08_01~02` 기준 주입·역할 프롬프트 → `agents/judge/prompts.py`: 역할(학생지원팀 정산 담당자 보조), 조항 원문, 결함 우선순위, "숫자를 만들지 말 것", "애매하면 D6"을 시스템 프롬프트에 주입.
- `lec08_03_quality`의 `CriterionScore(score 1~5, reason)`, `DetailedEvaluationResult(criteria_scores, feedback)`, `EnhancedOutlineEvaluator` → 검증자 LLM 루브릭. 기준: 결함-조항 일치, 분류 근거 타당성, 안내 문구 정확성, 안내 문구 공손함. 강의는 평균 3.5 이상 통과였지만 우리는 (평균−1)/4로 0~1 정규화해 코드 검증과 가중합하고 임계값 0.7을 쓴다.
- `lec08_04_cost`의 `TaskType` enum, `ModelConfig`, `ModelSelector.select(task_type)` → `llm/model_selector.py`. 판정은 `ORCHESTRATION`급, 검증은 `EVALUATION`으로 **판정과 다른 모델**을 쓴다(같은 모델의 같은 실수를 피하기 위해). `cache_control.py`의 `apply_cache_control_blocks` → 규칙 원문·결함 정의 블록에 적용.
- `lec08_05_01_file_comm`(workspace.py) → 에이전트 간 큰 산출물(파싱 결과, 계산표)은 `workspace/{claim_id}/`에 파일로 넘긴다.
- `lec08_05_02_context`(`ContextManager`, `COMPACTION_THRESHOLD=128000`, `SUMMARIZATION_THRESHOLD=100000`, `compact_context`) → 선택. 영수증이 많은 건이나 재판정이 길어질 때만 켠다.

---

## 10. 저장소 구조

```
pathfinder-agent/
├── CLAUDE.md                      # 이 문서 (또는 @PRD.md)
├── pyproject.toml                 # Python 3.11+
├── .env.example                   # OPENAI_API_KEY, LANGFUSE_*, PF_MODEL
├── config/
│   ├── rules.yaml                 # PF-R1~R6, 지원 항목, 한도, 숙박, 환율, 공휴일, 양식 매핑, 안내 문구
│   ├── models.yaml                # LiteLLM model_list, TaskType별 모델, 폴백, local(vLLM)
│   └── loss.yaml                  # 품질 손실 파라미터
├── data/
│   ├── testset/Pathfinder_정산_테스트셋_100건.xlsx
│   ├── forms/                     # 활동계획서.hwp, 활동보고서.hwp
│   └── samples/                   # 합성 보고서·영수증 PDF
├── reference/                     # 강의 코드 원본 (선택, 읽기 전용)
├── src/pathfinder/
│   ├── core/                      # lec04_01, lec06_02
│   │   ├── base_agent.py          # BaseAgent, MaxIterationError
│   │   ├── state.py               # BaseAgentState
│   │   ├── tool.py                # BaseTool, ToolResult
│   │   └── hitl.py                # HITLData
│   ├── llm/                       # lec02_01, lec02_02, lec08_04
│   │   ├── router.py              # CustomRouter, init_router
│   │   ├── observability.py       # setup_langfuse
│   │   ├── model_selector.py      # TaskType, ModelConfig, ModelSelector
│   │   └── cache.py               # apply_cache_control_blocks
│   ├── domain/
│   │   ├── models.py              # Claim, LineItem, Finding, LineResult, Decision
│   │   ├── rules.py               # rules.yaml 로더, 조항 조회
│   │   └── decision.py            # 결함 우선순위, 인정 금액, 판정 계산 (결정적)
│   ├── parsers/
│   │   ├── forms.py               # HWP(hwp5html) / PDF(pdfplumber) 소요예산·소요비용 표
│   │   ├── receipts.py            # xlsx/csv, PDF(LLM 필드 추출)
│   │   └── testset.py             # 100건 xlsx → Claim 목록 + 정답
│   ├── tools/                     # lec04_02, lec07_02, P4 Ch02
│   │   ├── fx.py                  # apply_date, FxTable.to_krw
│   │   ├── schedule.py            # lodging_nights
│   │   ├── checks.py              # is_supported, classify_transport, is_holiday
│   │   ├── dup_sql.py             # 중복 영수증 SQL 조회
│   │   ├── inspect_lines.py
│   │   ├── rule_search.py
│   │   ├── case_search.py
│   │   ├── ask_user.py            # AskUserQuestionTool
│   │   ├── submit_decision.py
│   │   └── schemas.py
│   ├── agents/                    # lec05 구성 (agent/evaluator/prompts/schemas/state/tools)
│   │   ├── intake/
│   │   ├── plan_checker/
│   │   ├── judge/
│   │   ├── verifier/              # ClaimVerifier, CriterionScore 루브릭
│   │   └── reporter/              # 학생 안내, 담당자 요약, 개선안 보고서
│   ├── orchestrator/              # lec06_01, lec06_02
│   │   ├── agent.py               # SettlementOrchestrator
│   │   └── state.py               # Phase enum, OrchestratorState
│   ├── memory/                    # P4 Ch02
│   │   ├── store.py               # SQLite 스키마와 접근
│   │   └── case_memory.py         # 담당자 결정 저장·검색
│   ├── context/                   # lec08_05 (선택)
│   │   ├── workspace.py
│   │   └── manager.py
│   ├── api/main.py                # P4 Ch01 FastAPI
│   └── ui/app.py                  # lec02_04 Streamlit
├── eval/
│   ├── run_eval.py                # --mode rules|llm|agent|agent+verifier, --set all|basic|hard
│   ├── metrics.py                 # 정확도, 결함 코드 P/R, 잘못된 승인·정정, 금액 오차, 인용 정확도
│   ├── loss.py                    # 품질 손실 환산
│   ├── sweep.py                   # 검증 임계값 0.5~0.9
│   ├── inject_errors.py           # 판정 결과 오염 후 검증자 적발률
│   ├── spc.py                     # 파레토, p-chart
│   └── reports/                   # 실행 결과 (json, png, md)
├── scripts/
│   ├── run_demo.py                # PF-015, PF-016, PF-025 데모
│   └── make_sample_docs.py
└── tests/
    ├── test_fx.py                 # 주말→금요일, JPY 100엔, 사사오입 .5
    ├── test_schedule.py           # 숙박 창, 비례 금액
    ├── test_checks.py             # 분류, 중복, 공휴일
    ├── test_decision.py           # 결함 우선순위, 한도, 사유서
    ├── test_rules_mode.py         # 100건 정답 비교
    ├── test_verifier.py           # 오염된 승인 적발
    ├── test_parsers.py            # 양식 헤더 행("2 숙박비") 건너뛰기
    └── test_api.py
```

---

## 11. 핵심 인터페이스

```python
# domain/models.py
class LineItem(BaseModel):
    claim_id: str; line_no: int; receipt_no: str
    item: str            # 신청 항목(칸 이름)
    detail: str          # 내역
    pay_date: date; currency: str
    amount_foreign: Decimal; claimed_krw: int
    has_evidence: bool
    check_in: date | None = None; check_out: date | None = None
    note: str | None = None          # 비고 ("2인 1실" 등)

class Claim(BaseModel):
    claim_id: str; domestic: bool; country: str; city: str
    event_start: date; event_end: date; depart: date; return_: date
    schedule_changed: bool; reason_doc: bool | None
    lines: list[LineItem]

class LineCalc(BaseModel):           # 도구가 계산, LLM은 읽기만
    fx_date: date | None; fx_rate: Decimal | None; correct_krw: int | None
    nights_total: int | None; nights_ok: int | None; prorated_krw: int | None
    duplicate: bool; holiday: bool; transport_hint: str | None

class LineJudgement(BaseModel):      # LLM이 submit_decision으로 제출
    line_no: int
    category: Literal["참가비","항공료","숙박비","보험료","국내교통비","식비","현지교통비","비자수수료","기타"]
    defect_code: Literal["", "D1","D2","D3","D4","D5","D6"]
    clause_ids: list[str]; message: str; rationale: str

class Decision(BaseModel):           # decision.compute_allowed가 완성
    claim_id: str
    lines: list[LineJudgement]
    allowed_krw: dict[int, int]; subtotal: int; total: int
    claim_level_defects: list[str]   # 사유서 누락 D3, 한도 D5
    verdict: Literal["승인","정정요청","담당자확인"]

# agents/verifier/schemas.py
class CriterionScore(BaseModel):     # lec08_03
    score: int  # 1~5
    reason: str

class VerificationResult(BaseModel):
    code_score: float                # 코드 재계산과 일치한 항목 비율 (결함 코드, 분류, 판정)
    rubric: dict[str, CriterionScore]
    score: float                     # 0.7*code + 0.3*rubric_norm
    hard_fail: bool                  # 승인인데 재계산 불일치
    passed: bool                     # score >= threshold and not hard_fail and not code_issues
    feedback: str
```

SQLite 스키마(`memory/store.py`).

```sql
claims(claim_id PK, payload_json, source, created_at)
decisions(id PK, claim_id, run_id, attempt, decision_json, verifier_json, verdict, created_at)
staff_reviews(id PK, claim_id, decision_id, action, staff_verdict, staff_agreed BOOL, comment, line_overrides_json, reviewed_at)
receipts_index(receipt_no, claim_id, student_key, line_no)     -- 중복 조회
case_memory(id PK, namespace, item, defect_code, summary, decision, created_at)
runs(run_id PK, mode, model_judge, model_verifier, threshold, started_at, metrics_json, state_json)
```

---

## 12. 평가 계획

### 비교 조건

- **A. LLM 단독**: 문서만 주고 판정과 금액까지 LLM이 계산(이전 실험 71.7%). 도구 없이 LLM이 숫자를 다루면 품질이 떨어진다는 기준선.
- **B. 에이전트(도구 사용), 검증자 없음**
- **C. 에이전트 + 검증자**(임계값 0.7, 재판정 최대 2회)
- **D. C + HITL**: 담당자확인으로 넘긴 건은 사람이 정답대로 처리한다고 가정. 자동 처리율과 사람 부담을 함께 본다.
- 참고 기준선: rules 모드(결정적 코드만, LLM 없음)와 사람 검토(30분/건, 정정 1~2회).

### 지표

- 판정 정확도(전체, 기본 60, 고난도 40)
- 잘못된 승인 수와 비율, 잘못된 정정요청 수와 비율
- 결함 코드별 precision, recall (특히 D1 분류, D2 숙박, D6 에스컬레이션)
- 인정 총액 정확 일치율과 금액 오차 합
- 근거 조항 인용 정확도
- 담당자확인 비율, 재판정 횟수 분포
- 건당 비용(USD), 지연(초)
- 품질 손실: 시간 손실(분)과 금액 손실(원)을 조건별로 환산해 사람 기준선과 비교

### 검증자 효과 분석

- B와 C의 차이로 검증자가 잡아낸 오류 수와 줄어든 잘못된 승인 수를 보인다.
- `inject_errors.py`: C의 정답 판정 일부를 일부러 오염(결함 코드 삭제, 승인으로 바꾸기, 분류 바꾸기)한 뒤 검증자 적발률을 잰다. 이전 프로토타입에서 오염된 승인이 score 0.727인데도 하드 실패로 걸렸다.
- `sweep.py`: 임계값 0.5~0.9에서 잘못된 승인 수와 담당자확인 비율의 트레이드오프 곡선을 그린다. 임계값을 고른 근거로 보고서에 넣는다.

### 프로세스 개선 분석

- 결함 코드 파레토(`spc.py`) → 상위 원인에 대한 개선안: 보고서 양식에서 식비·현지교통비 칸 제거 또는 '지원 불가' 표시, 계획서 단계 안내(shift-left), 숙박 인정 기간 자동 계산 안내, 공휴일·2인 1실 규칙 확정 요청.
- 1차 통과율 p-chart: 합성 주차별 데이터로 개선 전후 관리도를 그린다(시뮬레이션임을 명시).
- DMAIC 틀로 정리: Define(신청·검토 품질), Measure(기준선 30분, 정정 1~2회), Analyze(파레토, 원인), Improve(에이전트 + 양식 개선), Control(p-chart, 담당자 일치율).
- 담당자 일치율: 실제 운영(섀도 런) 시 `staff_agreed`로 에이전트-담당자 일치도(kappa)를 측정하는 계획을 적는다.

### 목표치 (MVP 기준, 결과에 따라 조정)

- rules 모드: 기본 60건 100%, 정답 수식과 같은 규칙이므로 불일치가 있으면 코드 버그로 본다
- C 조건: 판정 정확도 95% 이상, 잘못된 승인 0건, 인용 정확도 100%
- 건당 비용 $0.01 미만, 지연 15초 이하

---

## 13. 마일스톤과 완료 조건

**M0 환경**: pyproject, `.env.example`, `config/*.yaml`, LiteLLM 라우터, Langfuse 선택 연결. 완료 조건: `python -c "from pathfinder.llm.router import init_router"` 통과, 더미 호출 1회 트레이스 확인.

**M1 도메인과 결정적 도구**: models, rules, fx, schedule, checks, decision, testset 파서. 완료 조건: 단위 테스트 통과, `run_eval --mode rules`가 기본 60건 판정·인정 총액 100% 일치, 100건 전체 결과 리포트 생성(고난도에서 rules가 틀리는 건 목록화 → LLM이 해결해야 할 대상).

**M2 코어와 판정 에이전트**: core(BaseAgent, BaseTool, ToolResult), 도구 5개, JudgeAgent, 프롬프트(기준 주입, 캐시). 완료 조건: 100건 B 조건 실행, 지표 저장.

**M3 검증자와 재판정 루프**: ClaimVerifier(코드 검증 + 루브릭), ModelSelector로 다른 모델, 재판정 2회, 하드 실패 규칙. 완료 조건: C 조건 실행, 오류 주입 테스트 통과.

**M4 오케스트레이터, HITL, 접수, 메모리**: SettlementOrchestrator, HITLData 중단·재개, IntakeAgent + AskUserQuestion, SQLite store, 사례 메모리. 완료 조건: PF-015/016/025 데모가 중단 → 담당자 응답 → 재개까지 동작, staff_reviews 기록.

**M5 계획서 심사 보조, 메일 흐름, 문서 파싱, 리포트**: PlanReviewAgent와 계획서 HITL, 정정 메일 발송 승인과 outbox, 재제출 재점검, 최종 환급 보고와 완료 메일, HWP/PDF 파서, Reporter(LLM 문구 + 평가자 루프, 개선안 보고서). 완료 조건: 합성 계획서·문서로 계획서 → 정산 → 완료 메일까지 end-to-end.

**M6 평가 보고**: A~D 조건, 임계값 스윕, 품질 손실, 파레토, p-chart. 완료 조건: `eval/reports/summary.md`와 그림 파일.

**M7 API와 화면(선택)**: FastAPI, Streamlit. 완료 조건: `uvicorn`과 `streamlit run`으로 데모.

---

## 14. 확장 계획 (보고서용)

**1단계 Pathfinder 운영 준비**: 한국은행 ECOS 매매기준율 연동, 공휴일 달력, PDF·사진 영수증 추출, 담당자와 섀도 런(`staff_agreed` 수집), 양식 개선 제안.

**2단계 연구비 출장비 규칙 팩** (연구지원팀 인터뷰 기반): 별도 `rules_research.yaml`과 같은 엔진을 쓴다.
- 출장신청서와 필수 증빙(이름표 등 참석 증빙) 확인
- 숙식 제공 시 중복 지급 확인: 가장 흔한 불인정이자 학생 실수. 학회 프로그램을 LLM이 읽어 제공 식사를 찾고 식비 반납액을 코드로 계산(기내식·조식 겹침 포함)
- 숙박 1박 25만 원 초과: 출장기관 지정 숙소면 인정, 아니면 차액 반납
- 취소수수료: 대부분 반납(본인 귀책)
- 택시·개인카드 결제: 소명자료와 사전 전문기관 협의 필요 → 담당자확인
- 차량 동승은 소유주만, 유류비 = 거리 × 단가
- 테스트셋: 스마트 연구행정 가이드(prnd.postech.ac.kr) 여비 사례 2,020건(인정 601, 불인정 255, 판단필요 589, 참고 575)에서 합성
- 기준선: 건당 10~20분 검토. 기대 효과는 "정보와 모든 증빙서류를 검토해야 하는 시간 절감"(연구지원팀 답변)

**3단계 확대**: POVIS 연동, 계획서 단계 shift-left, 파레토·p-chart 대시보드, 다른 정산 업무로 확장, AIR센터 Agent Hub(교내 GPU, vLLM)에 배포.

---

## 15. 제약과 보안

- 합성 데이터만 사용. 실제 서류로 시험하려면 학생지원팀과 먼저 협의한다.
- 실제 영수증 개인정보는 교외 반출이 어려울 수 있으므로 운영 단계는 교내 vLLM 또는 AIR센터 Agent Hub를 전제로 한다. Langfuse 클라우드에는 합성 데이터만 보낸다.
- 환율은 가상값이다. 실제 운영 전에는 ECOS 고시값으로 교체한다.
- 최종 결정은 담당자가 한다. 에이전트는 초안과 근거를 낸다.
- API 키와 개인 이메일 등은 코드와 로그에 남기지 않는다.

---

## 16. 미결 사항

- 공휴일 결제 환율 기준, 2인 1실 분담 규칙 → 학생지원팀 확인 전까지 D6
- 정정 1회의 담당자·학생 소요 시간 실측값 → 지금은 `loss.yaml` 가정값
- 에이전트 초안을 볼 때 담당자 검토 시간 → 섀도 런에서 측정
- 영수증 파일의 실제 형식(PDF 묶음인지 이미지인지) → 데모는 xlsx/csv + PDF
