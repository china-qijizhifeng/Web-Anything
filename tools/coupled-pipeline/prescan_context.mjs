/**
 * Zero-dependency helper for loading WebAnything's 0-LLM Full-mode pre-scan context
 * (`evidence/web_graph/graph.json`, `coverage_report.json`, `risk_gates.json`) into the
 * Coupled Explorer+Builder prompt while keeping JIT task-grounded mode untouched.
 */

import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

export function loadPrescanContext(evidenceRoot) {
  const graphDir = path.join(evidenceRoot, "web_graph");
  const graphPath = path.join(graphDir, "graph.json");
  if (!existsSync(graphPath)) return null;
  try {
    const graph = JSON.parse(readFileSync(graphPath, "utf8"));
    const riskPath = path.join(graphDir, "risk_gates.json");
    const covPath = path.join(graphDir, "coverage_report.json");
    const riskGates = existsSync(riskPath) ? JSON.parse(readFileSync(riskPath, "utf8")) : null;
    const coverage = existsSync(covPath) ? JSON.parse(readFileSync(covPath, "utf8")) : null;
    const templates = Array.isArray(graph.templates) ? graph.templates : [];
    const convLine =
      coverage && coverage.stop_reason
        ? `- Exploration convergence: stop_reason=${coverage.stop_reason}, complete=${Boolean(coverage.is_exploration_complete)}, in_page_states=${coverage.in_page_states_total ?? 0} (screenshots=${coverage.in_page_screenshots_total ?? 0}), js_routes=${coverage.js_discovered_routes_total ?? 0}, remaining_frontier=${coverage.remaining_frontier_count ?? 0}.`
        : null;
    const lines = [
      "Pre-scanned 0-LLM Web Site Map & Risk Gates (DSW-Hybrid Full-Mode Accelerator):",
      `- Graph manifest: ${graphPath} (${templates.length} deduplicated route families, ${(graph.edges || []).length} edges).`,
      ...(convLine ? [convLine] : []),
      "- These public routes, screenshots, assets, and inline SVG bundles (*.svgs.json) are ALREADY captured under evidence/authorized-browser-export/routes/. Do NOT waste turns mechanically re-crawling them; jump straight into building and revisit the live source only on demand for interactive details or uncaptured gaps.",
    ];
    for (const tpl of templates.slice(0, 18)) {
      const authNote = tpl.auth_redirect_detected ? " [AUTH_GATED]" : "";
      const arch = tpl.page_archetype ? ` [${tpl.page_archetype}->${tpl.recommended_depth_tier || "interactive_read"}]` : "";
      const seoNote = tpl.seo_noise && tpl.seo_noise.seo_noise_detected ? " [SEO_NOISE_PRUNE]" : "";
      const inPageList = Array.isArray(tpl.in_page_states) ? tpl.in_page_states : [];
      const inPageShots = inPageList
        .filter((s) => s && s.screenshot)
        .slice(0, 2)
        .map((s) => `${s.trigger_label || s.state_id}->${s.screenshot}`);
      const statesNote =
        inPageList.length > 0
          ? `, in_page_states=${inPageList.length}${inPageShots.length > 0 ? ` [${inPageShots.join("; ")}]` : ""}`
          : "";
      lines.push(
        `  * ${tpl.template_id} ${tpl.activity || "/"} (${tpl.title_hint || ""}${authNote})${arch}${seoNote} — svgs=${tpl.inline_svg_count ?? 0}${statesNote}, screenshot=${tpl.sample_screenshot || "none"}`,
      );
    }
    if (coverage && Array.isArray(coverage.qr_only_boundaries) && coverage.qr_only_boundaries.length > 0) {
      lines.push(
        `- Official PC QR-only App boundaries (${coverage.qr_only_boundaries.length}): ${coverage.qr_only_boundaries.map((r) => r.route).slice(0, 8).join(", ")}. Upgrade these into usable interactive local transactional pages (\`upgraded_from_qr\`) wrapped in the shared site shell and grounded in mobile App/domain semantics (excluded from PC SSIM penalty).`,
      );
    }
    if (coverage && Array.isArray(coverage.headless_degraded_routes) && coverage.headless_degraded_routes.length > 0) {
      lines.push(
        `- Headless-degraded source routes (${coverage.headless_degraded_routes.length}): ${coverage.headless_degraded_routes.map((r) => r.canonical_local_route || r.source_url).slice(0, 8).join(", ")}. Do NOT treat blank or copyright-footer-only headless captures as visual truth, and NEVER launch visible/headed (\`--headed\`) browser windows autonomously (which steal user desktop focus); record them as evidence limitations or reuse existing valid evidence.`,
      );
    }
    if (coverage && Array.isArray(coverage.seo_noise_routes) && coverage.seo_noise_routes.length > 0) {
      lines.push(
        `- SEO directory noise detected (${coverage.seo_noise_routes.length} routes): prune or deterministically rewrite href-less directory <a> dumps so preflight_browser dead-link audit passes cleanly.`,
      );
    }
    if (coverage && Array.isArray(coverage.auth_gated_routes) && coverage.auth_gated_routes.length > 0) {
      lines.push(
        `- Auth-gated routes (${coverage.auth_gated_routes.length}): ${coverage.auth_gated_routes.map((r) => r.canonical_local_route || r.requested_url).slice(0, 8).join(", ")}. Do NOT mistake login walls for page content.`,
      );
    }
    const wavePlanPath = path.join(graphDir, "wave-plan.json");
    if (existsSync(wavePlanPath)) {
      try {
        const wp = JSON.parse(readFileSync(wavePlanPath, "utf8"));
        const w1 = ((wp.wave1_base || {}).families || []).map((f) => f.id).join(", ");
        const shards = ((wp.wave2_parallel || {}).shards || [])
          .map((s) => {
            const fams = (s.families || []).map((f) => f.id).join("+");
            const rCount = Array.isArray(s.owned_routes) ? s.owned_routes.length : (s.families || []).length;
            const gCount = Array.isArray(s.owned_risk_gates) ? s.owned_risk_gates.length : 0;
            return `${s.shard_id}(${fams}; routes=${rCount}, gates=${gCount}, weight=${s.complexity_weight ?? rCount})`;
          })
          .join("; ");
        const disjointOk = wp.disjoint_check && wp.disjoint_check.passed ? "4-way_disjoint=PASS" : "4-way_disjoint=CHECK";
        lines.push(
          `- Fork-Join Wave Plan (${wavePlanPath}, ${disjointOk}): Wave 1 shared base=[${w1 || "home"}]; Wave 2 disjoint shards=[${shards || "none"}]. Follow modular \`modules/<shard>.py::install(app, get_conn)\` + declarative \`seeds/<idx>_<shard>.py::apply_seed(conn)\` contracts.`,
        );
        const boundaryFams = Array.isArray(wp.boundary_families) ? wp.boundary_families : [];
        if (boundaryFams.length > 0) {
          const bSummary = boundaryFams
            .slice(0, 12)
            .map((f) => `${f.id}(${f.scope_category || "boundary"})`)
            .join(", ");
          lines.push(
            `- P1 Peripheral Boundary Scope (${boundaryFams.length} families: ${bSummary}): marketing/pricing/sales, legal/help docs, and third-party OAuth/SSO routes. Provide clean non-404 graceful local boundary pages or handoffs wrapped in the shared site shell; do NOT burn core P0 build time reproducing enterprise sales forms, external OAuth providers, or 100+ marketing subpages.`,
          );
        }
      } catch {
        // Ignore malformed optional wave plan
      }
    }
    if (riskGates && Array.isArray(riskGates.risk_gates) && riskGates.risk_gates.length > 0) {
      lines.push(
        `- Risk gates (${riskGates.risk_gates.length}, policy=sandbox_bold, see ${riskPath}): implement each irreversible upstream control below as a working local SQLite reversible sandbox action (restored by /_reset):`,
      );
      for (const gate of riskGates.risk_gates.slice(0, 12)) {
        lines.push(`  * [${gate.category}] ${gate.route} -> "${gate.label}" (${gate.element_id})`);
      }
    }
    const ledgerPath = path.join(evidenceRoot, "fidelity_ledger", "fidelity_ledger.json");
    const shardsPath = path.join(evidenceRoot, "fidelity_ledger", "affected_shards.json");
    if (existsSync(ledgerPath)) {
      try {
        const ledger = JSON.parse(readFileSync(ledgerPath, "utf8"));
        const c = ledger.counts || {};
        lines.push(
          `- 1:1 Fidelity Ledger (${ledgerPath}): overall=${ledger.overall_1to1_pct ?? 0}% (verified_1to1=${c.verified_1to1 ?? 0}, upgraded_from_qr=${c.upgraded_from_qr ?? 0}, risk_blocked=${c.risk_blocked ?? 0}, headless_degraded=${c.headless_degraded ?? 0}, missing_evidence=${c.missing_evidence ?? 0}, missing_impl=${c.missing_impl ?? 0}, visual_mismatch=${c.visual_mismatch ?? 0}, interaction_broken=${c.interaction_broken ?? 0}; visible_recapture=${ledger.visible_recapture_url_count ?? 0}). Always keep \`route_map.json\` updated for any renamed local route so visual diff maps 100% of source captures.`,
        );
        const dnf = Array.isArray(ledger.do_not_fabricate_routes) ? ledger.do_not_fabricate_routes : [];
        if (dnf.length > 0) {
          lines.push(
            `- HARD DO-NOT-FABRICATE ROUTES (${dnf.length}): ${dnf.slice(0, 10).join(", ")}. Their source captures hit risk-control/CAPTCHA/412 or headless degradation. NEVER invent fake business pages over them; pause for user-visible recapture instead.`,
          );
        }
      } catch {
        // Ignore malformed optional ledger
      }
    }
    if (existsSync(shardsPath)) {
      try {
        const ash = JSON.parse(readFileSync(shardsPath, "utf8"));
        const frozen = Array.isArray(ash.frozen_verified_routes) ? ash.frozen_verified_routes : [];
        const aff = Array.isArray(ash.affected_shards) ? ash.affected_shards : [];
        if (aff.length > 0) {
          lines.push(
            `- TARGETED SHARD REPAIR SCOPE (${shardsPath}): edit ONLY affected families=[${aff.map((s) => `${s.family}(${(s.routes || []).length})`).slice(0, 10).join(", ")}]. Do NOT regress already verified_1to1 frozen routes (${frozen.length}): ${frozen.slice(0, 12).join(", ")}.`,
          );
        }
      } catch {
        // Ignore malformed optional affected shards
      }
    }
    return lines.join("\n");
  } catch {
    return null;
  }
}

export function buildPrescanPromptSection(evidenceRoot, { taskGrounded = false } = {}) {
  if (taskGrounded) return "";
  const block = loadPrescanContext(evidenceRoot);
  return block ? `\n${block}\n` : "";
}
