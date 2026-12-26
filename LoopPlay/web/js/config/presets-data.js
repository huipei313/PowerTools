/* 由 tools/sync_presets.py 从 presets/*.json 生成，请勿手改。 */
(function (root) { (root.LP = root.LP || {}).presets = [
 {
  "id": "01_buck_type3",
  "data": {
   "schema": "loopplay/1",
   "name": "同步 Buck · Type III",
   "description": "通用 12 V→3.3 V 电压模示例，双零点补偿 LC 双极点。",
   "dataSource": "理论计算",
   "topology": {
    "type": "buck",
    "params": {
     "Vin": 12,
     "Vout": 3.3,
     "Iout": 5,
     "L": 4.7e-06,
     "Co": 0.00015,
     "rL": 0.012,
     "rC": 0.004,
     "fsw": 500000.0,
     "Vm": 1
    }
   },
   "compensator": {
    "type": "type3",
    "form": "pz",
    "params": {
     "fi": 1200,
     "fz1": 4000,
     "fz2": 6000,
     "fp1": 250000.0,
     "fp2": 250000.0
    }
   }
  }
 },
 {
  "id": "02_boost_rhpz",
  "data": {
   "schema": "loopplay/1",
   "name": "Boost · RHPZ 限制带宽",
   "description": "通用 12 V→24 V 示例，穿越频率被右半平面零点限制。",
   "dataSource": "理论计算",
   "topology": {
    "type": "boost",
    "params": {
     "Vin": 12,
     "Vout": 24,
     "Iout": 2,
     "L": 2.2e-05,
     "Co": 0.00047,
     "rL": 0.03,
     "rC": 0.01,
     "fsw": 300000.0,
     "Vm": 1
    }
   },
   "compensator": {
    "type": "type3",
    "form": "pz",
    "params": {
     "fi": 30,
     "fz1": 500,
     "fz2": 800,
     "fp1": 150000.0,
     "fp2": 50000.0
    }
   }
  }
 },
 {
  "id": "03_fsbb_auto",
  "data": {
   "schema": "loopplay/1",
   "name": "四开关 Buck-Boost · 自动模式",
   "description": "改变 Vin 可观察 Buck / 过渡 / Boost 三种模式切换。",
   "dataSource": "理论计算",
   "topology": {
    "type": "fsbb",
    "params": {
     "mode": "auto",
     "band": 0.1,
     "Vin": 24,
     "Vout": 12,
     "Iout": 4,
     "L": 1e-05,
     "Co": 0.00022,
     "rL": 0.015,
     "rC": 0.005,
     "fsw": 300000.0,
     "Vm": 1
    }
   },
   "compensator": {
    "type": "type3",
    "form": "pz",
    "params": {
     "fi": 150,
     "fz1": 1500,
     "fz2": 2500,
     "fp1": 150000.0,
     "fp2": 120000.0
    }
   }
  }
 },
 {
  "id": "04_flyback_opto",
  "data": {
   "schema": "loopplay/1",
   "name": "隔离反激 · 光耦极点",
   "description": "CCM 反激，含 RHPZ 与 10 kHz 光耦极点。",
   "dataSource": "理论计算",
   "topology": {
    "type": "flyback",
    "params": {
     "Vin": 48,
     "Vout": 12,
     "Iout": 4,
     "n": 3,
     "L": 0.00012,
     "Co": 0.001,
     "rL": 0.08,
     "rC": 0.02,
     "fsw": 120000.0,
     "Vm": 1,
     "opto": true,
     "fOpto": 10000.0,
     "optoGain": 1
    }
   },
   "compensator": {
    "type": "type3",
    "form": "pz",
    "params": {
     "fi": 20,
     "fz1": 300,
     "fz2": 500,
     "fp1": 60000.0,
     "fp2": 40000.0
    }
   }
  }
 },
 {
  "id": "05_llc_fha",
  "data": {
   "schema": "loopplay/1",
   "name": "LLC · FHA 增益与 ZVS 边界",
   "description": "半桥 LLC；环路部分为准静态近似，仅供低频趋势参考。",
   "dataSource": "理论计算",
   "topology": {
    "type": "llc",
    "params": {
     "bridge": "half",
     "fsMode": "solve",
     "fsw": 100000.0,
     "Vin": 400,
     "Vout": 24,
     "Iout": 10,
     "n": 8.5,
     "Lr": 6e-05,
     "Cr": 4.2e-08,
     "Lm": 0.0003,
     "Co": 0.001,
     "rC": 0.005,
     "rW": 0.01,
     "Kvco": 50000.0,
     "Coss": 2e-10,
     "tDead": 3e-07
    }
   },
   "compensator": {
    "type": "type2",
    "form": "pz",
    "params": {
     "fi": 400,
     "fz1": 3000,
     "fp1": 50000
    }
   }
  }
 },
 {
  "id": "06_buck_digital",
  "data": {
   "schema": "loopplay/1",
   "name": "数字 Buck · Tustin + 1 拍延迟",
   "description": "同一 Buck 改为数字控制，可拖动延迟观察相位滞后。",
   "dataSource": "理论计算",
   "topology": {
    "type": "buck",
    "params": {
     "Vin": 12,
     "Vout": 3.3,
     "Iout": 5,
     "L": 4.7e-06,
     "Co": 0.00015,
     "rL": 0.012,
     "rC": 0.004,
     "fsw": 500000.0,
     "Vm": 1
    }
   },
   "compensator": {
    "type": "type3",
    "form": "pz",
    "params": {
     "fi": 700,
     "fz1": 3500,
     "fz2": 5000,
     "fp1": 200000.0,
     "fp2": 200000.0
    }
   },
   "digital": {
    "enabled": true,
    "fs": 500000.0,
    "delay": 1
   }
  }
 },
 {
  "id": "07_buck_input_filter",
  "data": {
   "schema": "loopplay/1",
   "name": "Buck · 输入滤波器不稳定演示",
   "description": "欠阻尼 LC 输入滤波器触发 Middlebrook 告警；打开 Rd-Cd 阻尼可恢复。",
   "dataSource": "理论计算",
   "topology": {
    "type": "buck",
    "params": {
     "Vin": 12,
     "Vout": 3.3,
     "Iout": 10,
     "L": 4.7e-06,
     "Co": 0.00015,
     "rL": 0.012,
     "rC": 0.004,
     "fsw": 500000.0,
     "Vm": 1
    }
   },
   "compensator": {
    "type": "type3",
    "form": "pz",
    "params": {
     "fi": 1200,
     "fz1": 4000,
     "fz2": 6000,
     "fp1": 250000.0,
     "fp2": 250000.0
    }
   },
   "filter": {
    "enabled": true,
    "stages": "1",
    "L1": 4.7e-06,
    "C1": 1e-05,
    "r1": 0.005,
    "damping": false,
    "Rd": 0.6,
    "Cd": 6.8e-05
   }
  }
 },
 {
  "id": "08_custom_s",
  "data": {
   "schema": "loopplay/1",
   "name": "自定义 S 域 · 二阶对象 + PI",
   "description": "多项式系数输入示例（降幂）。",
   "dataSource": "理论计算",
   "topology": {
    "type": "custom",
    "params": {
     "domain": "s",
     "input": "poly",
     "num": "1",
     "den": "1e-6, 2e-3, 1"
    }
   },
   "compensator": {
    "type": "pi",
    "form": "gain",
    "params": {
     "Kp": 0.5,
     "Ki": 300
    }
   }
  }
 },
 {
  "id": "09_custom_z",
  "data": {
   "schema": "loopplay/1",
   "name": "自定义 Z 域 · 零极点输入",
   "description": "fs=10 kHz 的离散对象，配 Tustin 离散化 PI 与 1 拍延迟。",
   "dataSource": "理论计算",
   "topology": {
    "type": "custom",
    "params": {
     "domain": "z",
     "input": "zpk",
     "zeros": "-0.9",
     "poles": "0.95, 0.8",
     "gain": "0.005",
     "fs": 10000.0
    }
   },
   "compensator": {
    "type": "pi",
    "form": "gain",
    "params": {
     "Kp": 0.6,
     "Ki": 300
    }
   },
   "digital": {
    "enabled": true,
    "fs": 10000.0,
    "delay": 1
   }
  }
 }
]; })(typeof window !== 'undefined' ? window : globalThis);
