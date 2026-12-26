/* 闯关难度声明：数组为随机区间 [下限, 上限, 'lin'?]，默认对数均匀分布。新增难度或对象只改此文件。 */
(function (root) {
  'use strict';
  const LP = root.LP = root.LP || {};

  const buck = {
    type: 'buck', title: '同步 Buck', compensators: ['type3'],
    params: { Vin: [9, 24], Vout: [1.2, 5], Iout: [3, 15], L: [1e-6, 6.8e-6], Co: [1e-4, 6e-4], rL: [0.004, 0.02], rC: [0.001, 0.008], fsw: [3e5, 8e5], Vm: [0.8, 2, 'lin'] },
  };
  const boost = {
    type: 'boost', title: 'Boost（RHPZ）', compensators: ['type3'],
    params: { Vin: [8, 14], Vout: [20, 36], Iout: [0.8, 3], L: [6.8e-6, 3.3e-5], Co: [1e-4, 6e-4], rL: [0.01, 0.05], rC: [0.003, 0.02], fsw: [2e5, 5e5], Vm: [0.8, 2, 'lin'] },
  };
  const flyback = {
    type: 'flyback', title: '反激 Flyback（RHPZ + 光耦）', compensators: ['type3'],
    params: { Vin: [36, 60], Vout: [5, 15], Iout: [1.5, 5], n: [2, 5], L: [4e-5, 1.5e-4], Co: [3e-4, 1.5e-3], rL: [0.03, 0.12], rC: [0.005, 0.03], fsw: [1e5, 2.5e5], Vm: [0.8, 2, 'lin'], opto: true, fOpto: [1.5e4, 5e4], optoGain: 1 },
  };
  const fsbb = {
    type: 'fsbb', title: '四开关 Buck-Boost（过渡区）', compensators: ['type3'],
    params: { mode: 'buckboost', band: 0.1, Vin: [10, 16], Vout: [10, 16], Iout: [2, 6], L: [3.3e-6, 1.5e-5], Co: [2e-4, 8e-4], rL: [0.008, 0.03], rC: [0.002, 0.01], fsw: [2e5, 5e5], Vm: [0.8, 2, 'lin'] },
  };

  const startPz = { type2: { fi: [30, 3e4], fz1: [200, 3e4], fp1: [2e4, 5e5] }, type3: { fi: [30, 3e4], fz1: [300, 3e4], fz2: [500, 5e4], fp1: [5e4, 5e5], fp2: [6e4, 5e5] } };
  const startRc = {
    type2: { R2: [1e3, 1e5], C1: [1e-9, 1e-7], C2: [1e-11, 1e-9] },
    type3: { R2: [1e3, 1e5], C1: [1e-9, 1e-7], C2: [1e-11, 1e-9], R3: [50, 2e3], C3: [3e-10, 2e-8] },
  };

  const base = { R1: 1e4, start: { pz: startPz, rc: startRc } };
  LP.levels = [
    Object.assign({}, base, { id: 'easy', name: '入门', desc: 'Buck，直接调零极点', points: 100, form: 'pz', plants: [buck], fcWindow: 1.8, pmFloor: 45, pmCeil: 50, pmSlack: 12, gmFloor: 6, rhpzRatio: 0.35 }),
    Object.assign({}, base, { id: 'normal', name: '进阶', desc: 'Buck / Boost，调阻容，含 RHPZ 约束', points: 200, form: 'rc', plants: [buck, boost], fcWindow: 1.5, pmFloor: 45, pmCeil: 55, pmSlack: 8, gmFloor: 6, rhpzRatio: 0.3 }),
    Object.assign({}, base, { id: 'hard', name: '困难', desc: 'Boost / 反激 / 四管，窗口更窄并限制阶跃偏差', points: 350, form: 'rc', plants: [boost, flyback, fsbb], fcWindow: 1.3, pmFloor: 45, pmCeil: 60, pmSlack: 5, gmFloor: 8, rhpzRatio: 0.25, peakSlack: 1.35 }),
    Object.assign({}, base, { id: 'expert', name: '专家', desc: '数字控制，带采样与计算延迟', points: 500, form: 'pz', digital: { delays: [0.5, 1, 1.5] }, plants: [buck, boost, fsbb], fcWindow: 1.25, pmFloor: 45, pmCeil: 60, pmSlack: 4, gmFloor: 6, rhpzRatio: 0.25, peakSlack: 1.3 }),
  ];
})(typeof window !== 'undefined' ? window : globalThis);
