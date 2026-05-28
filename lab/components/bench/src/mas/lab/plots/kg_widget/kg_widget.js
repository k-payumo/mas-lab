/**
 * KGWidget — Standalone MAS Knowledge-Graph visualiser (Cytoscape.js)
 *
 * Usage
 * -----
 *   const w = new KGWidget(containerEl, kgData, { panelMode: 'open', layout: 'dagre' });
 *   w.setData(newKgData);   // live-update
 *   w.destroy();
 *
 * Options
 * -------
 *   panelMode   'open' | 'closed' | 'hover'   default: 'open'
 *   layout      'dagre' | 'cose-bilkent' | 'cose'  default: 'dagre'
 *   maxNodes    number  default: 300
 *   title       string  default: ''
 *
 * CDN deps (must be loaded before this script):
 *   cytoscape@3.30.2   cytoscape-cose-bilkent@4.1.0   dagre@0.8.5   cytoscape-dagre@2.5.0   cytoscape-svg@0.4.0
 */
(function (global) {
  'use strict';

  // ─── Colour scheme (aligned with kg_graph_renderer.py _NODE_STYLE) ────────
  const NODE_STYLE = {
    Session:             { bg: '#334155', fg: '#94a3b8', size: 36 },
    Run:                 { bg: '#1e3a5f', fg: '#60a5fa', size: 28 },
    Agent:               { bg: '#3b0764', fg: '#c084fc', size: 32 },
    Worker:              { bg: '#4c1d95', fg: '#ddd6fe', size: 26 },
    MASCall:             { bg: '#1e4d8c', fg: '#93c5fd', size: 22 },
    AgentCall:           { bg: '#1d4ed8', fg: '#bfdbfe', size: 22 },
    LLMCall:             { bg: '#0c4a6e', fg: '#7dd3fc', size: 20 },
    ToolCall:            { bg: '#78350f', fg: '#fde68a', size: 20 },
    ProcessingCall:      { bg: '#1e3a5f', fg: '#a5b4fc', size: 18 },
    GovernanceEvent:     { bg: '#422006', fg: '#fbbf24', size: 18 },
    ContextContribution: { bg: '#1e3a5f', fg: '#67e8f9', size: 14 },
    CallAnnotation:      { bg: '#1c1917', fg: '#a8a29e', size: 14 },
    State:               { bg: '#064e3b', fg: '#34d399', size: 16 },
    Transition:          { bg: '#14532d', fg: '#86efac', size: 14 },
    Tool:                { bg: '#451a03', fg: '#fb923c', size: 24 },
    LLM:                 { bg: '#0c4a6e', fg: '#38bdf8', size: 24 },
    Skill:               { bg: '#2d1b69', fg: '#a78bfa', size: 24 },
  };
  const NODE_STYLE_DEFAULT = { bg: '#1e293b', fg: '#94a3b8', size: 18 };

  const EDGE_COLORS = {
    calls:       '#6366f1', part_of:    '#818cf8',
    produces:    '#22d3ee', uses_tool:  '#f59e0b',
    invokes:     '#a78bfa', contains:   '#34d399',
    leads_to:    '#f87171', governed_by:'#fbbf24',
  };
  const EDGE_COLOR_DEFAULT = '#475569';

  // ─── Layouts available ─────────────────────────────────────────────────────
  const LAYOUTS = {
    'dagre':       { name: 'dagre', rankDir: 'TB', spacingFactor: 1.25, padding: 20 },
    'dagre-lr':    { name: 'dagre', rankDir: 'LR', spacingFactor: 1.25, padding: 20 },
    'cose-bilkent':{ name: 'cose-bilkent', idealEdgeLength: 80, nodeRepulsion: 8000, animate: false },
    'cose':        { name: 'cose', animate: false },
  };

  // ─── Short label helper ────────────────────────────────────────────────────
  function shortLabel(n) {
    const keys = ['agentId','agentName','name','toolName','llmName','modelName','processingName','label','callId'];
    for (const k of keys) {
      const v = n[k];
      if (v && String(v) !== (n.id || '')) {
        const s = String(v);
        return s.length > 22 ? s.slice(0, 21) + '…' : s;
      }
    }
    const fallback = n.id || n.node_type || '?';
    return fallback.length > 22 ? fallback.slice(0, 21) + '…' : fallback;
  }

  // ─── Build Cytoscape elements from KG JSON ─────────────────────────────────
  function buildElements(kg, activeNodeTypes, activeEdgeTypes, maxNodes) {
    const nodes = (kg.nodes || []).slice(0, maxNodes);
    const nodeIds = new Set(nodes.map(n => n.id || n.node_type));
    const elements = [];

    for (const n of nodes) {
      const nid   = n.id || n.node_type || '?';
      const ntype = n.node_type || '';
      if (activeNodeTypes && !activeNodeTypes.has(ntype)) continue;
      const style = NODE_STYLE[ntype] || NODE_STYLE_DEFAULT;
      // Tooltip: drop verbose blobs
      const skipped = new Set(['content','prompt','completion','inputContent','outputContent','toolArguments','toolOutput']);
      const tip = Object.fromEntries(Object.entries(n).filter(([k, v]) => !skipped.has(k) && v != null));
      elements.push({ group: 'nodes', data: {
        id: nid, label: shortLabel(n), node_type: ntype,
        bg: style.bg, fg: style.fg, size: style.size,
        tip: JSON.stringify(tip, null, 2),
      }});
    }

    const visibleIds = new Set(elements.map(e => e.data.id));
    let edgeIdx = 0;
    for (const e of (kg.edges || [])) {
      const src = e.source || e.from  || e.from_id  || e.source_id || '';
      const tgt = e.target || e.to    || e.to_id    || e.target_id || '';
      if (!src || !tgt || !visibleIds.has(src) || !visibleIds.has(tgt)) continue;
      const rel = e.relation || e.type || e.label || e.edge_type || '';
      if (activeEdgeTypes && activeEdgeTypes.size > 0 && !activeEdgeTypes.has(rel)) continue;
      elements.push({ group: 'edges', data: {
        id: `e${edgeIdx++}`, source: src, target: tgt,
        label: rel.length > 16 ? rel.slice(0, 15) + '…' : rel,
        color: EDGE_COLORS[rel] || EDGE_COLOR_DEFAULT,
      }});
    }
    return elements;
  }

  // ─── Cytoscape stylesheet ──────────────────────────────────────────────────
  const CY_STYLE = [
    { selector: 'node', style: {
        'background-color': 'data(bg)',
        'label': 'data(label)',
        'color': 'data(fg)',
        'font-size': 10,
        'text-valign': 'center', 'text-halign': 'center',
        'text-wrap': 'wrap', 'text-max-width': 'data(size)',
        'width': 'data(size)', 'height': 'data(size)',
        'border-width': 1.5, 'border-color': '#334155',
        'transition-property': 'border-color, border-width',
        'transition-duration': '0.15s',
    }},
    { selector: 'node:selected', style: {
        'border-color': '#f0abfc', 'border-width': 3,
    }},
    { selector: 'node:hover', style: {
        'border-color': '#94a3b8', 'border-width': 2,
    }},
    { selector: 'edge', style: {
        'line-color': 'data(color)', 'target-arrow-color': 'data(color)',
        'target-arrow-shape': 'triangle',
        'curve-style': 'bezier',
        'width': 1.2,
        'label': 'data(label)',
        'font-size': 8, 'color': '#64748b',
        'text-rotation': 'autorotate',
        'opacity': 0.75,
    }},
    { selector: 'edge:selected', style: { 'opacity': 1, 'width': 2.5 }},
  ];

  // ─── Main widget class ─────────────────────────────────────────────────────
  function KGWidget(container, kg, opts) {
    opts = Object.assign({ panelMode: 'open', layout: 'dagre', maxNodes: 300, title: '' }, opts || {});
    this._container  = container;
    this._kg         = kg || { nodes: [], edges: [] };
    this._opts       = opts;
    this._cy         = null;
    this._activeNodeTypes = null; // null = all
    this._activeEdgeTypes = null; // null = all
    this._currentLayout   = opts.layout;

    container.classList.add('kg-widget');
    if (opts.panelMode === 'open') container.classList.add('kg-panel-open');

    this._buildDOM();
    this._populateFilters();
    this._render();
    this._bindEvents();
  }

  KGWidget.prototype._buildDOM = function () {
    const panelOpen  = this._opts.panelMode === 'open';
    const titleHtml  = this._opts.title
      ? `<span class="kg-title">${this._opts.title}</span>` : '';

    this._container.innerHTML = `
      <div class="kg-toolbar">
        <button class="kg-btn kg-panel-toggle" title="Toggle filter panel">⊞ Filters</button>
        ${titleHtml}
        <div class="kg-toolbar-right">
          <select class="kg-layout-select" title="Layout algorithm">
            <option value="dagre" selected>Dagre ↓</option>
            <option value="dagre-lr">Dagre →</option>
            <option value="cose-bilkent">CoSE-Bilkent</option>
            <option value="cose">CoSE</option>
          </select>
          <button class="kg-btn kg-fit-btn" title="Fit graph">⊡ Fit</button>
          <button class="kg-btn kg-export-btn" title="Export SVG">↓ SVG</button>
        </div>
      </div>
      <div class="kg-body">
        <div class="kg-panel${panelOpen ? '' : ' kg-panel-hidden'}">
          <div class="kg-panel-section">
            <div class="kg-panel-header">
              Node types
              <span class="kg-check-all" data-target="node">all</span>
              <span class="kg-check-none" data-target="node">none</span>
            </div>
            <div class="kg-node-type-list"></div>
          </div>
          <div class="kg-panel-section">
            <div class="kg-panel-header">
              Edge types
              <span class="kg-check-all" data-target="edge">all</span>
              <span class="kg-check-none" data-target="edge">none</span>
            </div>
            <div class="kg-edge-type-list"></div>
          </div>
          <div class="kg-panel-section kg-stats-section">
            <div class="kg-stats"></div>
          </div>
        </div>
        <div class="kg-main">
          <div class="kg-cy-container"></div>
          <div class="kg-detail kg-detail-hidden">
            <button class="kg-detail-close">✕</button>
            <div class="kg-detail-content"></div>
          </div>
        </div>
      </div>
    `;

    this._panelEl      = this._container.querySelector('.kg-panel');
    this._cyContainerEl= this._container.querySelector('.kg-cy-container');
    this._detailEl     = this._container.querySelector('.kg-detail');
    this._detailContent= this._container.querySelector('.kg-detail-content');
    this._statsEl      = this._container.querySelector('.kg-stats');
    this._nodeListEl   = this._container.querySelector('.kg-node-type-list');
    this._edgeListEl   = this._container.querySelector('.kg-edge-type-list');
    this._layoutSelect = this._container.querySelector('.kg-layout-select');
  };

  KGWidget.prototype._populateFilters = function () {
    const kg = this._kg;

    // Node types
    const nodeTypes = [...new Set((kg.nodes || []).map(n => n.node_type || ''))].filter(Boolean).sort();
    this._nodeListEl.innerHTML = nodeTypes.map(t => {
      const s = NODE_STYLE[t] || NODE_STYLE_DEFAULT;
      return `<label class="kg-filter-row">
        <input type="checkbox" class="kg-node-cb" value="${t}" checked>
        <span class="kg-type-dot" style="background:${s.bg};color:${s.fg}">${t}</span>
      </label>`;
    }).join('');

    // Edge types
    const edgeTypes = [...new Set((kg.edges || []).map(e => e.relation || e.type || e.label || e.edge_type || '').filter(Boolean))].sort();
    this._edgeListEl.innerHTML = edgeTypes.length
      ? edgeTypes.map(t => `<label class="kg-filter-row">
          <input type="checkbox" class="kg-edge-cb" value="${t}" checked>
          <span class="kg-type-label">${t}</span>
        </label>`).join('')
      : '<span class="kg-muted">No labelled edges</span>';

    this._updateActiveFilters();
    this._updateStats();
  };

  KGWidget.prototype._updateActiveFilters = function () {
    const nodeCbs = this._nodeListEl.querySelectorAll('.kg-node-cb');
    const edgeCbs = this._edgeListEl.querySelectorAll('.kg-edge-cb');

    const uncheckedNodes = [...nodeCbs].filter(cb => !cb.checked).map(cb => cb.value);
    this._activeNodeTypes = uncheckedNodes.length === 0 ? null : (() => {
      const all = new Set([...nodeCbs].map(cb => cb.value));
      uncheckedNodes.forEach(v => all.delete(v));
      return all;
    })();

    const checkedEdges = [...edgeCbs].filter(cb => cb.checked).map(cb => cb.value);
    this._activeEdgeTypes = (edgeCbs.length === 0 || checkedEdges.length === edgeCbs.length)
      ? null : new Set(checkedEdges);
  };

  KGWidget.prototype._updateStats = function () {
    const nodeCount = (this._kg.nodes || []).length;
    const edgeCount = (this._kg.edges || []).length;
    const maxNodes  = this._opts.maxNodes;
    const truncated = nodeCount > maxNodes ? ` (showing ${maxNodes})` : '';
    this._statsEl.textContent = `${nodeCount} nodes · ${edgeCount} edges${truncated}`;
  };

  KGWidget.prototype._render = function () {
    const elements = buildElements(
      this._kg,
      this._activeNodeTypes,
      this._activeEdgeTypes,
      this._opts.maxNodes,
    );
    const layoutConf = LAYOUTS[this._currentLayout] || LAYOUTS['dagre'];

    if (this._cy) {
      this._cy.destroy();
      this._cy = null;
    }

    if (!window.cytoscape) {
      this._cyContainerEl.innerHTML = '<div class="kg-error">cytoscape.js not loaded.</div>';
      return;
    }

    this._cy = window.cytoscape({
      container: this._cyContainerEl,
      elements:  elements,
      style:     CY_STYLE,
      layout:    layoutConf,
      wheelSensitivity: 0.2,
    });

    const cy = this._cy;
    const self = this;

    cy.on('tap', 'node', function (evt) {
      const d = evt.target.data();
      let html = `<strong>${d.label}</strong><span class="kg-detail-type">${d.node_type}</span>`;
      if (d.tip) {
        try {
          const obj = JSON.parse(d.tip);
          html += '<dl class="kg-prop-list">';
          for (const [k, v] of Object.entries(obj)) {
            const display = typeof v === 'object' ? JSON.stringify(v).slice(0, 80) : String(v).slice(0, 120);
            html += `<dt>${k}</dt><dd>${display}</dd>`;
          }
          html += '</dl>';
        } catch (_) { html += `<pre>${d.tip.slice(0, 400)}</pre>`; }
      }
      self._detailContent.innerHTML = html;
      self._detailEl.classList.remove('kg-detail-hidden');
    });

    cy.on('tap', function (evt) {
      if (evt.target === cy) self._detailEl.classList.add('kg-detail-hidden');
    });

    cy.on('layoutstop', function () { cy.fit(undefined, 24); });
  };

  KGWidget.prototype._bindEvents = function () {
    const self = this;

    // Panel toggle button
    this._container.querySelector('.kg-panel-toggle').addEventListener('click', function () {
      self._panelEl.classList.toggle('kg-panel-hidden');
    });

    // Layout selector
    this._layoutSelect.addEventListener('change', function () {
      self._currentLayout = this.value;
      if (self._cy) {
        const conf = LAYOUTS[self._currentLayout] || LAYOUTS['dagre'];
        self._cy.layout(conf).run();
      }
    });

    // Fit button
    this._container.querySelector('.kg-fit-btn').addEventListener('click', function () {
      if (self._cy) self._cy.fit(undefined, 24);
    });

    // SVG export
    this._container.querySelector('.kg-export-btn').addEventListener('click', function () {
      self._exportSVG();
    });

    // Node type checkboxes
    this._nodeListEl.addEventListener('change', function () {
      self._updateActiveFilters();
      self._render();
      self._updateStats();
    });

    // Edge type checkboxes
    this._edgeListEl.addEventListener('change', function () {
      self._updateActiveFilters();
      self._render();
    });

    // Check-all / check-none
    this._container.addEventListener('click', function (evt) {
      const btn = evt.target.closest('.kg-check-all, .kg-check-none');
      if (!btn) return;
      const target  = btn.dataset.target;
      const checked = btn.classList.contains('kg-check-all');
      const list = target === 'node' ? self._nodeListEl : self._edgeListEl;
      list.querySelectorAll('input[type=checkbox]').forEach(cb => { cb.checked = checked; });
      self._updateActiveFilters();
      self._render();
      if (target === 'node') self._updateStats();
    });

    // Detail panel close
    this._detailEl.querySelector('.kg-detail-close').addEventListener('click', function () {
      self._detailEl.classList.add('kg-detail-hidden');
    });
  };

  KGWidget.prototype._exportSVG = function () {
    if (!this._cy) return;
    let svg;
    try {
      // cytoscape-svg plugin
      svg = this._cy.svg({ full: true, bg: '#0f172a' });
    } catch (_) {
      // Fallback: plain SVG via PNG URI (approximate)
      const png = this._cy.png({ full: true, bg: '#0f172a' });
      const link = document.createElement('a');
      link.href = png;
      link.download = 'kg.png';
      link.click();
      return;
    }
    const blob = new Blob([svg], { type: 'image/svg+xml' });
    const url  = URL.createObjectURL(blob);
    const a    = document.createElement('a');
    a.href     = url;
    a.download = 'kg.svg';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  };

  KGWidget.prototype.setData = function (kg) {
    this._kg = kg || { nodes: [], edges: [] };
    this._populateFilters();
    this._render();
  };

  KGWidget.prototype.setLayout = function (name) {
    this._currentLayout = name;
    this._layoutSelect.value = name;
    if (this._cy) {
      const conf = LAYOUTS[name] || LAYOUTS['dagre'];
      this._cy.layout(conf).run();
    }
  };

  KGWidget.prototype.openPanel = function () {
    this._panelEl.classList.remove('kg-panel-hidden');
  };

  KGWidget.prototype.closePanel = function () {
    this._panelEl.classList.add('kg-panel-hidden');
  };

  KGWidget.prototype.destroy = function () {
    if (this._cy) { this._cy.destroy(); this._cy = null; }
    this._container.innerHTML = '';
    this._container.classList.remove('kg-widget', 'kg-panel-open');
  };

  // Expose
  global.KGWidget = KGWidget;

}(typeof window !== 'undefined' ? window : this));
