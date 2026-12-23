/* Gradient-boosted trees in the browser: exact LightGBM scores and exact path-dependent TreeSHAP. */
(function (root) {
  'use strict';
  const DEFAULT_LEFT = 1, MISSING_NAN = 2;

  function bytes(text) {
    if (typeof atob === 'function') return Uint8Array.from(atob(text), c => c.charCodeAt(0));
    return new Uint8Array(Buffer.from(text, 'base64'));
  }
  const unpack = (text, Type) => new Type(bytes(text).buffer);

  function loadHead(json) {
    if (json.format !== 'foul-forecast-trees-v1') throw new Error('Unknown model format');
    const sizes = unpack(json.tree_splits, Uint8Array);
    const bin = unpack(json.bin, Uint8Array), feature = unpack(json.feature, Uint8Array);
    const head = {
      features: json.features, boosters: json.boosters, init: json.init, feature,
      threshold: Float64Array.from(feature, (f, i) => json.thresholds[f][bin[i]]),
      left: unpack(json.left, Int8Array), right: unpack(json.right, Int8Array), flags: unpack(json.flags, Uint8Array),
      leaf: unpack(json.leaf, Float32Array), count: unpack(json.count, Uint32Array), trees: [],
    };
    let split = 0, leaf = 0;
    for (const size of sizes) {
      head.trees.push({ split, leaf, size });
      split += size;
      leaf += size + 1;
    }
    if (split !== feature.length || leaf !== head.leaf.length) throw new Error('Model arrays do not match');
    head.cover = covers(head);
    head.expected = expectedValue(head);
    return head;
  }

  function goesLeft(head, node, value) {
    if (value !== value) {
      if (head.flags[node] & MISSING_NAN) return (head.flags[node] & DEFAULT_LEFT) !== 0;
      value = 0;
    }
    return value <= head.threshold[node];
  }

  /* Raw score (log-odds) of one feature vector. */
  function score(head, x) {
    let total = head.init;
    for (const tree of head.trees) {
      let node = 0;
      while (node >= 0) {
        const at = tree.split + node;
        node = goesLeft(head, at, x[head.feature[at]]) ? head.left[at] : head.right[at];
      }
      total += head.leaf[tree.leaf + ~node];
    }
    return total / head.boosters;
  }

  function covers(head) {
    const cover = new Float64Array(head.feature.length);
    for (const tree of head.trees) {
      const visit = node => {
        if (node < 0) return head.count[tree.leaf + ~node];
        const at = tree.split + node;
        return (cover[at] = visit(head.left[at]) + visit(head.right[at]));
      };
      visit(0);
    }
    return cover;
  }

  function expectedValue(head) {
    let total = head.init;
    for (const tree of head.trees) {
      let sum = 0;
      for (let k = 0; k <= tree.size; k++) sum += head.leaf[tree.leaf + k] * head.count[tree.leaf + k];
      total += sum / head.cover[tree.split];
    }
    return total / head.boosters;
  }

  /* TreeSHAP (Lundberg et al. 2018, algorithm 2): contributions that sum to score - expected. */
  function shap(head, x) {
    const phi = new Float64Array(head.features.length);
    const MAX = 70;
    const feat = [], zero = [], one = [], weight = [];
    for (let d = 0; d < MAX; d++) {
      feat.push(new Int16Array(MAX)); zero.push(new Float64Array(MAX));
      one.push(new Float64Array(MAX)); weight.push(new Float64Array(MAX));
    }
    function extend(d, length, pz, po, pi) {
      const w = weight[d];
      feat[d][length] = pi; zero[d][length] = pz; one[d][length] = po;
      w[length] = length === 0 ? 1 : 0;
      for (let i = length - 1; i >= 0; i--) {
        w[i + 1] += po * w[i] * (i + 1) / (length + 1);
        w[i] = pz * w[i] * (length - i) / (length + 1);
      }
    }
    function unwoundSum(d, length, i) {
      const w = weight[d], po = one[d][i], pz = zero[d][i];
      let next = w[length], total = 0;
      for (let j = length - 1; j >= 0; j--) {
        if (po !== 0) {
          const t = next * (length + 1) / ((j + 1) * po);
          total += t;
          next = w[j] - t * pz * (length - j) / (length + 1);
        } else total += w[j] / pz * (length + 1) / (length - j);
      }
      return total;
    }
    function unwind(d, length, i) {
      const w = weight[d], po = one[d][i], pz = zero[d][i];
      let next = w[length];
      for (let j = length - 1; j >= 0; j--) {
        if (po !== 0) {
          const t = w[j];
          w[j] = next * (length + 1) / ((j + 1) * po);
          next = t - w[j] * pz * (length - j) / (length + 1);
        } else w[j] = w[j] * (length + 1) / (pz * (length - j));
      }
      for (let j = i; j < length; j++) {
        feat[d][j] = feat[d][j + 1]; zero[d][j] = zero[d][j + 1]; one[d][j] = one[d][j + 1];
      }
    }
    for (const tree of head.trees) {
      const recurse = (node, d, length, pz, po, pi) => {
        if (d > 0) {
          for (let i = 0; i < length; i++) {
            feat[d][i] = feat[d - 1][i]; zero[d][i] = zero[d - 1][i];
            one[d][i] = one[d - 1][i]; weight[d][i] = weight[d - 1][i];
          }
        }
        extend(d, length, pz, po, pi);
        if (node < 0) {
          const value = head.leaf[tree.leaf + ~node];
          for (let i = 1; i <= length; i++) {
            phi[feat[d][i]] += unwoundSum(d, length, i) * (one[d][i] - zero[d][i]) * value;
          }
          return;
        }
        const at = tree.split + node, f = head.feature[at];
        const nodeCover = child => child < 0 ? head.count[tree.leaf + ~child] : head.cover[tree.split + child];
        const isLeft = goesLeft(head, at, x[f]);
        const hot = isLeft ? head.left[at] : head.right[at], cold = isLeft ? head.right[at] : head.left[at];
        let iz = 1, io = 1, top = length;
        for (let i = 1; i <= length; i++) {
          if (feat[d][i] === f) {
            iz = zero[d][i]; io = one[d][i];
            unwind(d, length, i);
            top -= 1;
            break;
          }
        }
        recurse(hot, d + 1, top + 1, iz * nodeCover(hot) / head.cover[at], io, f);
        recurse(cold, d + 1, top + 1, iz * nodeCover(cold) / head.cover[at], 0, f);
      };
      recurse(0, 0, 0, 1, 1, -1);
    }
    return phi.map(v => v / head.boosters);
  }

  const sigmoid = z => 1 / (1 + Math.exp(-z));
  const api = { loadHead, score, shap, sigmoid };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ForecastTrees = api;
})(typeof self !== 'undefined' ? self : this);
