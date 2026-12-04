"""Generate a concise internal report from the audited numerical manifest."""
from collections import Counter
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    data = json.loads((HERE / "numerical_results.json").read_text())
    rows = data["rows"]
    index = {row["case"]: row for row in rows}
    main_rows = [row for row in rows if row["requested_ii"] in (1, 4)
                 and row["configuration"] in ("default", "greedy", "candidate", "uniform")]
    counts = Counter(row["verdict"] for row in rows)
    text = ["# DATE 转投：数值实验结果", "",
            "后续 9–65 FIFO 结构实验单列在 `STRUCTURAL_RESULTS.md`：新增 50 个 RTL 配置、三类 FIFOAdvisor solver、故障定位及独立 post-HLS 修复，不混入下方旧数值矩阵。", "",
            "由 `numerical_results.json` 自动生成；原始失败、工具限额和时序不满足均保留。",
            "这是实际执行记录，不是录用保证，也不代表任意 HLS RTL 的安全证明。", "",
            f"已完成 {len(rows)} 个配置：" + "、".join(f"{key}={value}" for key, value in sorted(counts.items())) + "。",
            f"主矩阵已完成 {len(main_rows)}/32 项。", "", "## 主矩阵", "",
            "| 算子 | N | 请求 II | 默认 depth=2 | 原子最小 | 候选 | 统一大缓存 |",
            "|---|---:|---:|---|---|---|---|"]
    for kernel in ["softmax", "layernorm"]:
        for n in [32, 128]:
            for ii in [1, 4]:
                states = [index.get(f"{kernel}_n{n}_ii{ii}/{c}", {}).get("verdict", "未完成")
                          for c in ["default", "greedy", "candidate", "uniform"]]
                text.append(f"| {kernel} | {n} | {ii} | " + " | ".join(states) + " |")
    text += ["", "候选配置检查了 8 类输入；两个 N、两个 II 共 64 次输出检查。",
             "请求 II=4 时，load 实际为 2，计算循环为 4。数值算法、容限和输入见实验协议。",
             "", "## 浅缓存消融及物理实施", "",
             "R=候选，R2=每通道至少两项，U=统一深度 N。",
             "周期数覆盖 8 次调用；BRAM 按 18-Kib blocks 计，不是 36-Kib tiles。",
             "Fmax 是此 OOC routed report 的关键路径换算，不是板级测试结果。", "",
             "| 算子 | 请求 II | 配置 | FIFO bits | 8 次调用周期 | LUT | FF | BRAM18 | DSP | Fmax MHz | 满足 5 ns |",
             "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for kernel in ["softmax", "layernorm"]:
        for ii in [1, 16]:
            for config, label in [("candidate", "R"), ("candidate2", "R2"), ("uniform", "U")]:
                if ii == 16 and config == "candidate":
                    continue
                row = index.get(f"{kernel}_n128_ii{ii}/{config}")
                if row is None:
                    text.append(f"| {kernel} | {ii} | {label} | — | 未完成 | — | — | — | — | — | — |")
                    continue
                impl = row["reports"]["implementation"] or {}
                fmax = impl.get("fmax_mhz")
                values = [kernel, str(ii), label, str(row["buffer_bits"]),
                          str(row.get("rtl_latency", {}).get("total", "—"))]
                values += [str(impl.get(key, "—")) for key in ["lut", "ff", "bram", "dsp"]]
                values += [f"{fmax:.2f}" if fmax else "—",
                           {True: "是", False: "否", None: "未完成"}[impl.get("timing_met")]]
                text.append("| " + " | ".join(values) + " |")
    text += ["", "II=1 的浮点递归累加不满足 5 ns：不能按 200 MHz 换算其运行时间。",
             "R2 消融增加少量浅缓存，以检验容量安全之外的吞吐损失。所有实施均保留 raw XML。",
             "", "## 自动基线", "",
             "- Vitis 从 depth=2 出发：layernorm 完成自动 sizing，其固定建议 "
             "xa=130, xb=257, m=s=2 经重新综合与普通 RTL co-sim 通过。",
             "- softmax 在内置 10 轮 deadlock-repair 限额处结束。这个结果是 SIZING_LIMIT，"
             "不是‘不存在有限深度解’；最终尝试的两个 gated depth 为 128 和 64。",
             "- FIFOAdvisor 的旧 width-only 适配漏掉同一状态中的输入等待，四次失败仍保留。"
             "新版修复、共同设计对照和独立 RTL 核验见下节及 `FIFOADVISOR_REPRODUCTION.md`。", "",
             "## 证据位置", "",
             "- `EXPERIMENT_PROTOCOL.md`：矩阵、命令、数值和资源口径。",
             "- `numerical_results.json` / `.csv`：所有配置及输入、日志、报告 hash。",
             "- `hls_work/date2027/numerical/`：逐配置 C++、testbench、Tcl、完整工具日志与报告。",
             "- `evidence_audit.json`：另外 20 份原始 RTL 日志与 304 项独立有限模型检查。",
             "- `static_sweep.json`：8–512 FIFO 静态扩展性原始复测。", "",
             "尚未由这些实验解决：任意 HLS 握手分组的自动恢复、更多大型完整应用，"
             "以及板级端到端运行。"]
    matched_path = HERE / "matched_baseline_results.json"
    if matched_path.exists():
        matched = json.loads(matched_path.read_text())
        text += ["", "## FIFOAdvisor 同条件实测", "",
                 "上游搜索算法不变；LightningSim 使用公开保留的本地兼容补丁，不能称为未修改版本。",
                 f"6 个实例 × 5 个种子 × 1,000 次采样；18 个新建 RTL 项目通过，"
                 f"{matched['prediction_rtl_agreements']} 项预测/RTL 检查全部一致，含未参与修复的 II=4 配置。",
                 "每个实例的 5 个种子选出同一深度向量，与 R2 完全一致。"
                 "此处是单次调用 latency，不是八次调用 throughput 优化结果。", "",
                 "| 算子 | N | 请求 II | R2 / FA FIFO bits | R2 / FA 周期 | 源级分析 s | HLS 综合 s | 冷 trace s | 搜索中位数 ms |",
                 "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for row in matched["rows"]:
            text.append(f"| {row['kernel']} | {row['n']} | {row['ii']} | "
                        f"{row['r2_bits']} / {row['fa_bits']} | {row['r2_cycles']} / {row['fa_cycles']} | "
                        f"{row['source_seconds']:.3f} | {row['hls_synthesis_seconds']} | "
                        f"{row['cold_trace_seconds']:.3f} | {row['median_search_seconds']*1000:.2f} |")
        text += ["", "结论是这些固定模式在 HLS 前得到与 FIFOAdvisor 相同的深度和单次周期；"
                 "不是性能/资源支配，也不是全局最优证明。已有综合 trace 时，FIFOAdvisor 搜索非常快。",
                 "II=16 的 FIFOAdvisor 两个新 post-route 实现均满足 5 ns；"
                 "物理资源和 Fmax 必须读取 raw implementation report，不用其 BRAM 估算值代替。",
                 "详细结果和 hash：`matched_baseline_results.json` / `.csv`。"]
        text += ["", "独立重跑的 FA 物理报告与既有 R2 完全一致：", "",
                 "| N=128，II=16 | LUT | FF | BRAM18 | DSP | Fmax MHz |",
                 "|---|---:|---:|---:|---:|---:|"]
        for row in matched["rows"]:
            if row["ii"] != 16:
                continue
            impl = row["hls_results"]["fifoadvisor"]["reports"]["implementation"]
            prior = index[f"{row['kernel']}_n128_ii16/candidate2"]["reports"]["implementation"]
            assert all(impl[key] == prior[key] for key in ["lut", "ff", "bram", "dsp", "achieved_ns"])
            text.append(f"| {row['kernel']}（R2 = FA） | {impl['lut']} | {impl['ff']} | "
                        f"{impl['bram']} | {impl['dsp']} | {impl['fmax_mhz']:.2f} |")
    (HERE / "EXPERIMENT_RESULTS.md").write_text("\n".join(text) + "\n")
    print("Generated", HERE / "EXPERIMENT_RESULTS.md")
    ppa_rows = [index.get(f"{kernel}_n128_ii16/{config}")
                for kernel in ["softmax", "layernorm"] for config in ["candidate2", "uniform"]]
    if all(row and row["reports"]["implementation"] for row in ppa_rows):
        latex = [r"\begin{table}[t]", r"\centering",
                 r"\caption{Full numerical kernels, $N=128$, requested II=16: out-of-context post-route results. R2 uses a depth floor of two; U uses uniform depth $N$. B18 counts 18-Kib blocks.}",
                 r"\label{tab:numerical_ppa}", r"\small", r"\setlength{\tabcolsep}{3pt}",
                 r"\begin{tabular}{@{}lcrrrrr@{}}", r"\toprule",
                 r"Kernel & & LUT & FF & B18 & DSP & MHz\\", r"\midrule"]
        for row in ppa_rows:
            impl = row["reports"]["implementation"]
            name = "Softmax" if row["kernel"] == "softmax" else "Layer norm."
            label = "R2" if row["configuration"] == "candidate2" else "U"
            values = [name, label] + [str(impl[key]) for key in ["lut", "ff", "bram", "dsp"]]
            values.append(f"{impl['fmax_mhz']:.1f}")
            latex.append(" & ".join(values) + r"\\")
        latex += [r"\bottomrule", r"\end{tabular}", r"\end{table}"]
        (HERE / "numerical_ppa.tex").write_text("\n".join(latex) + "\n")


if __name__ == "__main__":
    main()
