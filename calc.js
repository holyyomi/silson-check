/*!
 * silson-check · 실손보험 전환 손익 계산 로직
 * 기준일 2026-12-11 / 숫자 근거와 가정은 README.md, 페이지의 '계산 기준 보기' 참조
 *
 * 요약
 * - 4세대 비급여 보험료 할인·할증: 금융위원회 2024.6.7 보도자료(2024.7.1 갱신분부터)
 *   직전 1년 비급여 보험금 지급액 5단계, 비급여 특약료에만 적용
 * - 4세대 자기부담: 급여 20% · 비급여 30%
 * - 5세대(2026.5.6 출시): 급여 20% · 중증 비급여 30% · 비중증 비급여 50%
 * - 비급여 특약료는 전체 보험료의 40%로 가정(금융위 2021 안내는 60% 수준)
 */
(function (root, factory) {
  var api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.SilsonCalc = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  var BI_RATIO = 0.40;
  var TIE_LIMIT = 50000;

  var GEN = {
    1: {
      key: 1, label: "1세대", when: "2009.9 이전", gy: 0.00, bi: 0.00,
      note: "손해보험사 기준 자기부담 0%입니다. 생명보험사 가입은 급여 20%인 경우가 있습니다."
    },
    2: {
      key: 2, label: "2세대", when: "2009.10~2017.3", gy: 0.10, bi: 0.20,
      note: "선택형Ⅱ 기준 급여 10%·비급여 20%입니다. 표준형은 급여 20%입니다."
    },
    3: {
      key: 3, label: "3세대", when: "2017.4~2021.6", gy: 0.10, bi: 0.20,
      note: "선택형Ⅱ 기준 급여 10%·비급여 20%입니다. 표준형은 급여 20%·비급여 30%, 3대 비급여는 30%입니다."
    },
    4: {
      key: 4, label: "4세대", when: "2021.7~2026.5", gy: 0.20, bi: 0.30,
      note: "급여 20%·비급여 30%입니다. 2026년 5월 5일 판매가 끝났습니다."
    }
  };

  var TARGET = {
    4: {
      key: 4, label: "4세대", onSale: false, gy: 0.20, bi: 0.30,
      ratios: { 1: 0.30, 2: 0.50, 3: 0.90 },
      basis: "2021년 금융위원회 예시(40세 남성)에서 4세대 보험료가 1세대 대비 약 70%, 2세대 대비 약 50%, 3세대 대비 약 10% 낮았습니다."
    },
    5: {
      key: 5, label: "5세대", onSale: true, gy: 0.20, bi: 0.50,
      ratios: { 1: 0.21, 2: 0.35, 3: 0.63, 4: 0.70 },
      basis: "5세대 보험료는 4세대 대비 약 30%, 1·2세대 대비 50% 이상 낮습니다(금융위원회 2026.5.6)."
    }
  };

  function isRate(v) {
    return typeof v === "number" && isFinite(v) && v >= 0 && v <= 1;
  }

  function money(v) {
    var n = Number(v);
    if (!isFinite(n) || n < 0) return 0;
    return Math.round(n);
  }

  /* 직전 1년 비급여 보험금 지급액 → 등급과 할인·할증 계수 */
  function tierOf(amount) {
    var a = Number(amount) || 0;
    if (a <= 0) return { grade: 1, factor: -0.05, label: "1등급", effect: "할인 5% 내외", next: 1000000 };
    if (a < 1000000) return { grade: 2, factor: 0, label: "2등급", effect: "유지", next: 1000000 };
    if (a < 1500000) return { grade: 3, factor: 1, label: "3등급", effect: "할증 100%", next: 1500000 };
    if (a < 3000000) return { grade: 4, factor: 2, label: "4등급", effect: "할증 200%", next: 3000000 };
    return { grade: 5, factor: 3, label: "5등급", effect: "할증 300%", next: null };
  }

  /* 세대 평균 비율로 전환 후 보험료 추정 (추정치) */
  function estimatePremium(gen, target, curPremium) {
    var t = TARGET[target];
    if (!t) return 0;
    var r = t.ratios[gen];
    if (!r) return 0;
    return Math.round((money(curPremium) * r) / 1000) * 1000;
  }

  function estimateRange(gen, target, curPremium) {
    var mid = estimatePremium(gen, target, curPremium);
    return {
      mid: mid,
      lo: Math.round((mid * 0.9) / 1000) * 1000,
      hi: Math.round((mid * 1.12) / 1000) * 1000
    };
  }

  /*
   * compute({gen, target, curPremium, payout, gyega, newPremium, gy, bi})
   *  gen       1~4 (지금 가입한 세대)
   *  target    4|5 (비교할 상품. 4세대 가입자는 5세대로 자동 전환)
   *  curPremium 현재 월 보험료(원)
   *  payout    최근 1년 비급여 보험금 수령액(원)
   *  gyega     최근 1년 급여 본인부담 의료비(원)
   *  newPremium 전환 후 예상 월 보험료(원). 0/없음이면 추정
   *  gy, bi    자기부담률 직접 조정(0~1). 없으면 세대 대표값
   */
  function compute(input) {
    input = input || {};
    var genKey = Number(input.gen) || 3;
    var gen = GEN[genKey] || GEN[3];
    var targetKey = Number(input.target) || 4;
    var coerced = false;

    if (genKey === 4 && targetKey === 4) {
      targetKey = 5;
      coerced = true;
    }
    var tgt = TARGET[targetKey] || TARGET[4];

    var gy = isRate(input.gy) ? input.gy : gen.gy;
    var bi = isRate(input.bi) ? input.bi : gen.bi;

    var curPremium = money(input.curPremium);
    var payout = money(input.payout);
    var gyega = money(input.gyega);

    var estimated = !(Number(input.newPremium) > 0);
    var newPremium = estimated
      ? estimatePremium(genKey, targetKey, curPremium)
      : money(input.newPremium);

    // 비급여 진료비 추정: 지금 세대에서 받은 보험금을 (1 - 자기부담률)로 나눔
    var biCost = bi < 1 ? Math.round(payout / (1 - bi)) : payout;
    // 전환 후 세대에서 같은 진료비를 썼을 때 받을 보험금 = 할증 등급의 기준
    var newPayout = Math.round(biCost * (1 - tgt.bi));
    var tier = tierOf(newPayout);

    var curAnnual = curPremium * 12;
    var newAnnual = newPremium * 12;
    var premiumSave = curAnnual - newAnnual;

    var surcharge = Math.round(newPremium * BI_RATIO * tier.factor * 12);
    var biExtra = Math.round(biCost * (tgt.bi - bi));
    var gyExtra = Math.round(gyega * (tgt.gy - gy));
    var outIncrease = biExtra + gyExtra;

    var net = premiumSave - outIncrease - surcharge;
    var verdict = Math.abs(net) < TIE_LIMIT ? "tie" : net > 0 ? "switch" : "keep";

    var breakEvenBi = tgt.bi > bi ? Math.round(premiumSave / (tgt.bi - bi)) : null;
    var nextGap = tier.next === null ? null : Math.max(0, tier.next - newPayout);

    return {
      gen: gen,
      target: tgt,
      coerced: coerced,
      gy: gy,
      bi: bi,
      curPremium: curPremium,
      newPremium: newPremium,
      estimated: estimated,
      payout: payout,
      gyega: gyega,
      biCost: biCost,
      newPayout: newPayout,
      tier: tier,
      curAnnual: curAnnual,
      newAnnual: newAnnual,
      premiumSave: premiumSave,
      surcharge: surcharge,
      surchargeRate: tier.factor,
      biExtra: biExtra,
      gyExtra: gyExtra,
      outIncrease: outIncrease,
      net: net,
      verdict: verdict,
      breakEvenBi: breakEvenBi,
      nextGap: nextGap,
      threeYear: net * 3
    };
  }

  return {
    BI_RATIO: BI_RATIO,
    TIE_LIMIT: TIE_LIMIT,
    GEN: GEN,
    TARGET: TARGET,
    tierOf: tierOf,
    estimatePremium: estimatePremium,
    estimateRange: estimateRange,
    compute: compute
  };
});
