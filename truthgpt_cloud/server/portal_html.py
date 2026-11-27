"""
🛒 TruthGPT Cloud - Public Pricing, Stripe Checkout, Onboarding & Customer Portal HTML Views
Provides customer-facing self-service pages so real users can sign up, pay via Stripe Checkout,
receive their API key immediately after payment, view receipts, and manage subscriptions.
"""


def _shared_head(title: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=Outfit:wght@500;600;700;800&display=swap" rel="stylesheet">
  <style>
    :root {{
      --bg: #070a12;
      --card: rgba(17, 24, 39, 0.78);
      --border: rgba(255, 255, 255, 0.1);
      --text: #f3f4f6;
      --muted: #9ca3af;
      --indigo: #6366f1;
      --cyan: #06b6d4;
      --emerald: #10b981;
      --amber: #f59e0b;
      --rose: #f43f5e;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      background: var(--bg);
      background-image:
        radial-gradient(at 0% 0%, rgba(99, 102, 241, 0.14) 0px, transparent 50%),
        radial-gradient(at 100% 0%, rgba(6, 182, 212, 0.12) 0px, transparent 50%);
      color: var(--text);
      font-family: 'Inter', -apple-system, sans-serif;
      min-height: 100vh;
      line-height: 1.5;
    }}
    h1, h2, h3, h4 {{ font-family: 'Outfit', sans-serif; }}
    .wrap {{ max-width: 1240px; margin: 0 auto; padding: 2rem 1.5rem 4rem; }}
    .nav {{
      display: flex; justify-content: space-between; align-items: center;
      padding-bottom: 1.25rem; border-bottom: 1px solid var(--border);
      margin-bottom: 2.5rem; flex-wrap: wrap; gap: 1rem;
    }}
    .brand {{ display: flex; align-items: center; gap: 0.75rem; text-decoration: none; color: inherit; }}
    .brand-badge {{
      width: 42px; height: 42px; border-radius: 11px;
      background: linear-gradient(135deg, var(--indigo), var(--cyan));
      display: flex; align-items: center; justify-content: center; font-size: 1.35rem;
    }}
    .nav-links {{ display: flex; gap: 0.65rem; flex-wrap: wrap; align-items: center; }}
    .btn {{
      display: inline-flex; align-items: center; justify-content: center; gap: 0.45rem;
      padding: 0.65rem 1.15rem; border-radius: 10px; font-weight: 600; font-size: 0.88rem;
      cursor: pointer; border: none; text-decoration: none; transition: all 0.18s ease;
    }}
    .btn-primary {{ background: linear-gradient(135deg, var(--indigo), #4f46e5); color: #fff; }}
    .btn-primary:hover {{ filter: brightness(1.08); transform: translateY(-1px); }}
    .btn-emerald {{ background: linear-gradient(135deg, var(--emerald), #059669); color: #fff; }}
    .btn-emerald:hover {{ filter: brightness(1.08); transform: translateY(-1px); }}
    .btn-outline {{ background: rgba(255,255,255,0.05); border: 1px solid var(--border); color: var(--text); }}
    .btn-outline:hover {{ background: rgba(255,255,255,0.1); }}
    .btn-danger {{ background: rgba(244, 63, 94, 0.16); border: 1px solid rgba(244, 63, 94, 0.4); color: #fda4af; }}
    .card {{
      background: var(--card); border: 1px solid var(--border); border-radius: 16px;
      padding: 1.5rem; backdrop-filter: blur(12px);
    }}
    .pill {{
      display: inline-flex; align-items: center; gap: 0.4rem; padding: 0.3rem 0.75rem;
      border-radius: 999px; font-size: 0.75rem; font-weight: 600;
      background: rgba(99, 102, 241, 0.16); color: #a5b4fc; border: 1px solid rgba(99, 102, 241, 0.35);
    }}
    .input, select {{
      width: 100%; background: rgba(0, 0, 0, 0.42); border: 1px solid var(--border);
      color: var(--text); padding: 0.68rem 0.9rem; border-radius: 9px; font-size: 0.92rem;
      outline: none;
    }}
    .input:focus, select:focus {{ border-color: var(--indigo); }}
    .grid {{ display: grid; gap: 1.25rem; }}
    .modal-backdrop {{
      display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.82);
      z-index: 9999; align-items: center; justify-content: center; backdrop-filter: blur(6px);
    }}
    .code-box {{
      background: #02040a; border: 1px solid var(--border); border-radius: 10px;
      padding: 0.85rem 1rem; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.84rem; color: #a5b4fc; word-break: break-all;
    }}
  </style>
</head>"""


def get_pricing_html() -> str:
    return _shared_head("TruthGPT Cloud — Planes y Checkout") + """
<body>
  <div class="wrap">
    <nav class="nav">
      <a href="/pricing" class="brand">
        <div class="brand-badge">🌌</div>
        <div>
          <div style="font-size: 1.25rem; font-weight: 800;">TruthGPT Cloud</div>
          <div style="font-size: 0.8rem; color: var(--muted);">Verificación Formal Z3 SMT • Swarms Multi-Agente</div>
        </div>
      </a>
      <div class="nav-links">
        <span id="gatewayModePill" class="pill">Cargando pasarela...</span>
        <a href="/portal" class="btn btn-outline">👤 Mi Cuenta / Portal</a>
        <a href="/docs" class="btn btn-outline">📘 API Docs</a>
      </div>
    </nav>

    <div style="text-align: center; max-width: 760px; margin: 0 auto 2.25rem;">
      <h1 style="font-size: 2.35rem; font-weight: 800; margin-bottom: 0.65rem;">
        Elige tu plan de TruthGPT Cloud
      </h1>
      <p style="color: var(--muted); font-size: 1.02rem; margin-bottom: 1.35rem;">
        Comienza en segundos con pagos seguros vía Stripe y obtén tu API Key al instante tras confirmar el pago.
      </p>
      <div style="display: inline-flex; background: rgba(255,255,255,0.05); border: 1px solid var(--border); border-radius: 12px; padding: 0.3rem;">
        <button id="btnMonthly" class="btn btn-primary" onclick="setCycle('monthly')">Mensual</button>
        <button id="btnYearly" class="btn btn-outline" style="border:none;" onclick="setCycle('yearly')">Anual (2 meses gratis)</button>
      </div>
    </div>

    <div id="tiersGrid" class="grid" style="grid-template-columns: repeat(auto-fit, minmax(265px, 1fr)); margin-bottom: 3rem;">
      <div class="card" style="text-align: center; color: var(--muted);">Cargando planes...</div>
    </div>

    <div style="margin-bottom: 1.25rem; display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 0.5rem;">
      <div>
        <h2 style="font-size: 1.55rem;">⚡ Paquetes de Tokens On-Demand (Top-Up)</h2>
        <p style="color: var(--muted); font-size: 0.9rem;">Tokens acumulables que no caducan para picos de inferencia y pruebas formales.</p>
      </div>
    </div>
    <div id="packsGrid" class="grid" style="grid-template-columns: repeat(auto-fit, minmax(245px, 1fr));">
      <div class="card" style="text-align: center; color: var(--muted);">Cargando paquetes...</div>
    </div>
  </div>

  <!-- Modal Checkout -->
  <div id="checkoutModal" class="modal-backdrop">
    <div class="card" style="max-width: 470px; width: 92%; border-color: rgba(99,102,241,0.45);">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 1rem;">
        <div>
          <h3 id="chkTitle" style="font-size: 1.25rem;">Suscripción TruthGPT Cloud</h3>
          <p id="chkSubtitle" style="font-size: 0.84rem; color: var(--muted);">Completa tus datos para proceder al pago.</p>
        </div>
        <button class="btn btn-outline" style="padding: 0.3rem 0.65rem;" onclick="closeCheckout()">✕</button>
      </div>

      <div style="background: rgba(0,0,0,0.35); border: 1px solid var(--border); border-radius: 10px; padding: 0.9rem; margin-bottom: 1rem; display: flex; justify-content: space-between; align-items: center;">
        <span style="color: var(--muted); font-size: 0.88rem;">Total estimado:</span>
        <strong id="chkPrice" style="font-size: 1.35rem; color: #34d399;">$19.99 USD</strong>
      </div>

      <div style="display: flex; flex-direction: column; gap: 0.85rem; margin-bottom: 1.25rem;">
        <div>
          <label style="font-size: 0.8rem; color: var(--muted); display: block; margin-bottom: 0.3rem;">Nombre completo o Empresa</label>
          <input id="chkName" class="input" type="text" placeholder="Ej: Ana García / Acme AI" />
        </div>
        <div>
          <label style="font-size: 0.8rem; color: var(--muted); display: block; margin-bottom: 0.3rem;">Correo electrónico *</label>
          <input id="chkEmail" class="input" type="email" placeholder="tu@empresa.com" required />
        </div>
        <div id="chkPromoRow">
          <label style="font-size: 0.8rem; color: var(--muted); display: block; margin-bottom: 0.3rem;">Código promocional (opcional)</label>
          <input id="chkPromo" class="input" type="text" placeholder="Ej: TRUTH2026" />
        </div>
      </div>

      <div id="chkError" style="display: none; color: #fda4af; background: rgba(244,63,94,0.12); border: 1px solid rgba(244,63,94,0.35); border-radius: 8px; padding: 0.65rem; font-size: 0.83rem; margin-bottom: 1rem;"></div>

      <div style="display: flex; gap: 0.65rem;">
        <button class="btn btn-outline" style="flex: 1;" onclick="closeCheckout()">Cancelar</button>
        <button id="chkSubmitBtn" class="btn btn-emerald" style="flex: 2;" onclick="submitCheckout()">💳 Continuar al Pago</button>
      </div>
    </div>
  </div>

  <!-- Modal Sandbox Info -->
  <div id="sandboxBox" class="modal-backdrop">
    <div class="card" style="max-width: 470px; width: 92%; border-color: rgba(16,185,129,0.45);">
      <h3 style="margin-bottom: 0.5rem;">⚡ Checkout en Modo Sandbox</h3>
      <p style="font-size: 0.86rem; color: var(--muted); margin-bottom: 1rem;">
        STRIPE_SECRET_KEY aún no está configurada en el servidor. Puedes simular la confirmación para probar la activación y entrega de API Key.
      </p>
      <div class="code-box" id="sandboxSummary" style="margin-bottom: 1rem;"></div>
      <div style="display: flex; gap: 0.65rem;">
        <button class="btn btn-outline" style="flex: 1;" onclick="document.getElementById('sandboxBox').style.display='none'">Cerrar</button>
        <button class="btn btn-emerald" style="flex: 2;" onclick="confirmSandboxPurchase()">✅ Confirmar Prueba y Obtener API Key</button>
      </div>
    </div>
  </div>

  <script>
    let publicCfg = null;
    let currentCycle = 'monthly';
    let selectedItem = null;
    let pendingSandbox = null;

    async function loadPublicConfig() {
      const res = await fetch('/api/v1/cloud/billing/public-config');
      publicCfg = await res.json();
      const pill = document.getElementById('gatewayModePill');
      if (publicCfg.stripe_mode === 'live') {
        pill.textContent = '🔒 Stripe Live Seguro';
        pill.style.background = 'rgba(16,185,129,0.18)';
        pill.style.color = '#34d399';
        pill.style.borderColor = 'rgba(16,185,129,0.4)';
      } else if (publicCfg.stripe_mode === 'test') {
        pill.textContent = '🧪 Stripe Modo Test';
      } else {
        pill.textContent = '⚡ Modo Sandbox (Demo)';
      }
      renderTiers();
      renderPacks();
    }

    function setCycle(c) {
      currentCycle = c;
      document.getElementById('btnMonthly').className = c === 'monthly' ? 'btn btn-primary' : 'btn btn-outline';
      document.getElementById('btnYearly').className = c === 'yearly' ? 'btn btn-primary' : 'btn btn-outline';
      renderTiers();
    }

    function renderTiers() {
      if (!publicCfg) return;
      const grid = document.getElementById('tiersGrid');
      grid.innerHTML = publicCfg.tiers.map(t => {
        const price = currentCycle === 'yearly' ? t.price_yearly_usd : t.price_monthly_usd;
        const unit = currentCycle === 'yearly' ? '/año' : '/mes';
        const isPopular = t.tier_id === 'pro';
        const feats = (t.features_list || []).slice(0, 6).map(f => `<li style="margin-bottom:0.38rem; font-size:0.84rem; color:#d1d5db;">✓ ${escapeHtml(f)}</li>`).join('');
        return `
          <div class="card" style="display:flex; flex-direction:column; justify-content:space-between; ${isPopular ? 'border-color: rgba(99,102,241,0.7); box-shadow: 0 0 28px rgba(99,102,241,0.18);' : ''}">
            <div>
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.65rem;">
                <span class="pill">${escapeHtml(t.badge || t.tier_id)}</span>
                <span style="font-size:0.75rem; color:var(--muted);">${escapeHtml(t.smt_verification_level)}</span>
              </div>
              <h3 style="font-size:1.2rem; margin-bottom:0.35rem;">${escapeHtml(t.name)}</h3>
              <p style="font-size:0.82rem; color:var(--muted); min-height:2.4rem; margin-bottom:0.9rem;">${escapeHtml(t.tagline)}</p>
              <div style="font-size:2rem; font-weight:800; margin-bottom:1rem;">
                $${price.toFixed(2)} <span style="font-size:0.85rem; color:var(--muted); font-weight:500;">USD ${price > 0 ? unit : ''}</span>
              </div>
              <ul style="list-style:none; margin-bottom:1.25rem;">${feats}</ul>
            </div>
            <button class="btn ${isPopular ? 'btn-emerald' : 'btn-primary'}" style="width:100%;" onclick="openCheckout('tier', '${t.tier_id}', '${escapeHtml(t.name)}', ${price})">
              ${price === 0 ? '🚀 Crear Cuenta Gratis' : '💳 Suscribirse Ahora'}
            </button>
          </div>
        `;
      }).join('');
    }

    function renderPacks() {
      if (!publicCfg) return;
      const grid = document.getElementById('packsGrid');
      grid.innerHTML = publicCfg.token_packs.map(p => `
        <div class="card" style="display:flex; flex-direction:column; justify-content:space-between;">
          <div>
            <span class="pill" style="margin-bottom:0.6rem;">+${p.tokens.toLocaleString()} tokens</span>
            <h4 style="font-size:1.1rem; margin-bottom:0.3rem;">${escapeHtml(p.name)}</h4>
            <p style="font-size:0.82rem; color:var(--muted); margin-bottom:0.9rem;">${escapeHtml(p.description)}</p>
            <div style="font-size:1.65rem; font-weight:800; color:#34d399; margin-bottom:1rem;">$${p.price_usd.toFixed(2)} USD</div>
          </div>
          <button class="btn btn-outline" style="width:100%;" onclick="openCheckout('pack', '${p.pack_id}', '${escapeHtml(p.name)}', ${p.price_usd})">
            ⚡ Comprar Paquete
          </button>
        </div>
      `).join('');
    }

    function openCheckout(kind, id, label, price) {
      selectedItem = { kind, id, label, price };
      document.getElementById('chkTitle').textContent = label;
      document.getElementById('chkSubtitle').textContent = kind === 'pack'
        ? 'Compra única de tokens adicionales'
        : (price === 0 ? 'Registro instantáneo gratuito con API Key' : `Suscripción (${currentCycle === 'yearly' ? 'Anual' : 'Mensual'})`);
      document.getElementById('chkPrice').textContent = price === 0 ? 'GRATIS ($0.00)' : `$${price.toFixed(2)} USD`;
      document.getElementById('chkPromoRow').style.display = price === 0 ? 'none' : 'block';
      document.getElementById('chkError').style.display = 'none';
      document.getElementById('checkoutModal').style.display = 'flex';
    }

    function closeCheckout() {
      document.getElementById('checkoutModal').style.display = 'none';
    }

    async function submitCheckout() {
      const email = document.getElementById('chkEmail').value.trim();
      const name = document.getElementById('chkName').value.trim() || 'Cliente TruthGPT';
      const promo = document.getElementById('chkPromo').value.trim() || null;
      const errBox = document.getElementById('chkError');
      errBox.style.display = 'none';
      if (!email || !email.includes('@')) {
        errBox.textContent = 'Ingresa un correo electrónico válido.';
        errBox.style.display = 'block';
        return;
      }

      const btn = document.getElementById('chkSubmitBtn');
      btn.disabled = true;
      btn.textContent = 'Procesando...';

      try {
        const body = {
          email,
          name,
          tier_id: selectedItem.kind === 'tier' ? selectedItem.id : 'pro',
          pack_id: selectedItem.kind === 'pack' ? selectedItem.id : null,
          billing_cycle: selectedItem.kind === 'pack' ? 'one_time' : currentCycle,
          promo_code: promo,
        };
        const res = await fetch('/api/v1/cloud/auth/register-checkout', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          throw new Error(data.detail || data.error || 'No se pudo iniciar el checkout.');
        }

        if (data.free_signup) {
          sessionStorage.setItem('tgpt_recent_api_key', data.api_key || '');
          window.location.href = `/checkout/success?free=1&user_id=${encodeURIComponent(data.user_id)}`;
          return;
        }

        if (data.checkout_url && data.checkout_url.startsWith('http')) {
          window.location.href = data.checkout_url;
          return;
        }

        pendingSandbox = data;
        closeCheckout();
        document.getElementById('sandboxSummary').textContent =
          `Usuario: ${data.user_id} | Plan/Pack: ${selectedItem.label} | Monto: $${Number(data.amount_usd).toFixed(2)} USD`;
        document.getElementById('sandboxBox').style.display = 'flex';
      } catch (e) {
        errBox.textContent = e.message;
        errBox.style.display = 'block';
      } finally {
        btn.disabled = false;
        btn.textContent = '💳 Continuar al Pago';
      }
    }

    async function confirmSandboxPurchase() {
      if (!pendingSandbox) return;
      const res = await fetch('/api/v1/cloud/billing/checkout/complete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          user_id: pendingSandbox.user_id,
          tier_id: pendingSandbox.pack_id || pendingSandbox.tier_id,
          amount_usd: pendingSandbox.amount_usd,
          billing_cycle: pendingSandbox.billing_cycle || 'monthly',
          payment_method: 'stripe_card',
        }),
      });
      const done = await res.json();
      if (done.api_key) sessionStorage.setItem('tgpt_recent_api_key', done.api_key);
      window.location.href = `/checkout/success?sandbox=1&user_id=${encodeURIComponent(pendingSandbox.user_id)}&invoice_id=${encodeURIComponent(done.invoice ? done.invoice.invoice_id : '')}`;
    }

    function escapeHtml(s) {
      return String(s || '').replace(/[&<>"']/g, m => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[m]));
    }

    loadPublicConfig();
  </script>
</body>
</html>
"""


def get_checkout_success_html() -> str:
    return _shared_head("TruthGPT Cloud — Pago Confirmado") + """
<body>
  <div class="wrap" style="max-width: 760px;">
    <nav class="nav">
      <a href="/pricing" class="brand">
        <div class="brand-badge">🌌</div>
        <div><strong>TruthGPT Cloud</strong></div>
      </a>
      <div class="nav-links">
        <a href="/pricing" class="btn btn-outline">Planes</a>
        <a href="/portal" class="btn btn-primary">👤 Ir a Mi Portal</a>
      </div>
    </nav>

    <div class="card" id="statusCard" style="border-color: rgba(16,185,129,0.45);">
      <h2 id="title" style="margin-bottom: 0.5rem;">⏳ Verificando tu pago con Stripe...</h2>
      <p id="subtitle" style="color: var(--muted); margin-bottom: 1.25rem;">Estamos confirmando la transacción y activando tu cuenta.</p>
      <div id="detailsBox" style="display:none; flex-direction:column; gap:1rem;">
        <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 0.75rem;">
          <div style="background:rgba(0,0,0,0.3); padding:0.85rem; border-radius:10px; border:1px solid var(--border);">
            <div style="font-size:0.75rem; color:var(--muted);">Plan Activo</div>
            <div id="resTier" style="font-size:1.1rem; font-weight:700; color:#34d399;">-</div>
          </div>
          <div style="background:rgba(0,0,0,0.3); padding:0.85rem; border-radius:10px; border:1px solid var(--border);">
            <div style="font-size:0.75rem; color:var(--muted);">Usuario ID</div>
            <div id="resUser" style="font-size:0.92rem; font-family:monospace;">-</div>
          </div>
          <div style="background:rgba(0,0,0,0.3); padding:0.85rem; border-radius:10px; border:1px solid var(--border);">
            <div style="font-size:0.75rem; color:var(--muted);">Saldo Tokens Extra</div>
            <div id="resTokens" style="font-size:1.1rem; font-weight:700; color:#67e8f9;">0</div>
          </div>
        </div>

        <div id="apiKeySection" style="display:none;">
          <div style="font-size:0.85rem; font-weight:600; margin-bottom:0.4rem;">🔑 Tu Clave de API (guárdala en un lugar seguro):</div>
          <div style="display:flex; gap:0.5rem; align-items:center;">
            <div class="code-box" id="apiKeyValue" style="flex:1;"></div>
            <button class="btn btn-primary" onclick="copyKey()">📋 Copiar</button>
          </div>
        </div>

        <div>
          <div style="font-size:0.85rem; font-weight:600; margin-bottom:0.4rem;">🚀 Ejemplo rápido con cURL:</div>
          <pre class="code-box" id="curlSnippet" style="white-space:pre-wrap;"></pre>
        </div>
      </div>
    </div>
  </div>

  <script>
    async function verifyOnLoad() {
      const p = new URLSearchParams(window.location.search);
      const sessionId = p.get('session_id');
      const isFree = p.get('free') === '1';
      const isSandbox = p.get('sandbox') === '1';
      const uid = p.get('user_id');

      if (sessionId && (sessionId.startsWith('cs_live_') || sessionId.startsWith('cs_test_'))) {
        try {
          const res = await fetch('/api/v1/cloud/billing/checkout/verify-session?session_id=' + encodeURIComponent(sessionId));
          const data = await res.json();
          if (!res.ok || !data.success) {
            throw new Error(data.detail || data.error || 'No se pudo verificar el pago.');
          }
          showSuccess(data);
        } catch (err) {
          document.getElementById('title').textContent = '⚠️ Verificación pendiente';
          document.getElementById('subtitle').textContent = err.message;
        }
        return;
      }

      if (isFree || isSandbox) {
        const recentKey = sessionStorage.getItem('tgpt_recent_api_key');
        showSuccess({
          user_id: uid || 'cuenta_creada',
          tier: isFree ? 'free' : 'pro',
          purchased_tokens_balance: 0,
          api_key: recentKey || null,
        });
        return;
      }

      document.getElementById('title').textContent = '✅ Pago recibido';
      document.getElementById('subtitle').textContent = 'Ingresa a tu portal con tu API Key para revisar tu plan y facturas.';
    }

    function showSuccess(data) {
      document.getElementById('title').textContent = '🎉 ¡Cuenta activada y lista para usar!';
      document.getElementById('subtitle').textContent = 'Tu suscripción y comprobante ya quedaron registrados en TruthGPT Cloud.';
      document.getElementById('detailsBox').style.display = 'flex';
      document.getElementById('resTier').textContent = (data.tier || 'pro').toUpperCase();
      document.getElementById('resUser').textContent = data.user_id || '-';
      document.getElementById('resTokens').textContent = Number(data.purchased_tokens_balance || 0).toLocaleString();

      const key = data.api_key || sessionStorage.getItem('tgpt_recent_api_key');
      if (key) {
        sessionStorage.setItem('tgpt_customer_api_key', key);
        document.getElementById('apiKeySection').style.display = 'block';
        document.getElementById('apiKeyValue').textContent = key;
      }
      const origin = window.location.origin;
      document.getElementById('curlSnippet').textContent =
`curl -X POST ${origin}/api/v1/cloud/chat/completions \\
  -H "X-API-Key: ${key || 'TU_API_KEY'}" \\
  -H "Content-Type: application/json" \\
  -d '{"prompt": "Demuestra que (x+y)^2 >= 4xy", "enable_formal_verification": true}'`;
    }

    function copyKey() {
      const val = document.getElementById('apiKeyValue').textContent;
      navigator.clipboard.writeText(val);
    }

    verifyOnLoad();
  </script>
</body>
</html>
"""


def get_checkout_cancel_html() -> str:
    return _shared_head("TruthGPT Cloud — Pago Cancelado") + """
<body>
  <div class="wrap" style="max-width: 620px; padding-top: 5rem;">
    <div class="card" style="text-align: center;">
      <div style="font-size: 2.5rem; margin-bottom: 0.75rem;">ℹ️</div>
      <h2 style="margin-bottom: 0.5rem;">Pago cancelado</h2>
      <p style="color: var(--muted); margin-bottom: 1.5rem;">
        No se realizó ningún cargo a tu tarjeta. Puedes elegir otro plan o intentarlo de nuevo cuando estés listo.
      </p>
      <div style="display: flex; gap: 0.75rem; justify-content: center;">
        <a href="/pricing" class="btn btn-primary">Volver a Planes</a>
        <a href="/portal" class="btn btn-outline">Ir a Mi Portal</a>
      </div>
    </div>
  </div>
</body>
</html>
"""


def get_customer_portal_html() -> str:
    return _shared_head("TruthGPT Cloud — Portal de Cliente") + """
<body>
  <div class="wrap">
    <nav class="nav">
      <a href="/portal" class="brand">
        <div class="brand-badge">👤</div>
        <div>
          <div style="font-size: 1.25rem; font-weight: 800;">Portal de Cliente</div>
          <div style="font-size: 0.8rem; color: var(--muted);">Gestiona tu suscripción, cuotas, API keys y facturas</div>
        </div>
      </a>
      <div class="nav-links">
        <a href="/pricing" class="btn btn-primary">🛒 Ver Planes / Mejorar Plan</a>
        <button id="logoutBtn" class="btn btn-outline" style="display:none;" onclick="logoutKey()">🚪 Cambiar Clave</button>
      </div>
    </nav>

    <div id="authCard" class="card" style="max-width: 540px; margin: 2rem auto;">
      <h3 style="margin-bottom: 0.5rem;">🔑 Accede con tu API Key</h3>
      <p style="color: var(--muted); font-size: 0.88rem; margin-bottom: 1rem;">
        Introduce tu clave de API (<code>tgpt_cloud_live_...</code>) para consultar tu consumo, descargar facturas o abrir el portal de pagos de Stripe.
      </p>
      <div style="display: flex; gap: 0.5rem;">
        <input id="apiKeyInput" class="input" type="password" placeholder="tgpt_cloud_live_..." />
        <button class="btn btn-emerald" onclick="loginWithKey()">Entrar</button>
      </div>
      <p id="authErr" style="color: #fda4af; font-size: 0.83rem; margin-top: 0.65rem; display: none;"></p>
    </div>

    <div id="portalBody" style="display: none; flex-direction: column; gap: 1.5rem;">
      <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));">
        <div class="card">
          <div style="font-size:0.78rem; color:var(--muted);">Plan Actual</div>
          <div id="pTier" style="font-size:1.45rem; font-weight:800; color:#a5b4fc; margin:0.25rem 0;">-</div>
          <div id="pStatus" style="font-size:0.8rem; color:#34d399;">Estado: -</div>
        </div>
        <div class="card">
          <div style="font-size:0.78rem; color:var(--muted);">Consumo Diario</div>
          <div id="pTokens" style="font-size:1.45rem; font-weight:800; color:#67e8f9; margin:0.25rem 0;">0</div>
          <div id="pExtraTokens" style="font-size:0.8rem; color:var(--muted);">Extra Top-Up: 0</div>
        </div>
        <div class="card">
          <div style="font-size:0.78rem; color:var(--muted);">Total Facturado</div>
          <div id="pBilled" style="font-size:1.45rem; font-weight:800; color:#34d399; margin:0.25rem 0;">$0.00</div>
          <div id="pNextDate" style="font-size:0.8rem; color:var(--muted);">Próx. cobro: -</div>
        </div>
      </div>

      <div class="card" style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:1rem;">
        <div>
          <h3 style="margin-bottom:0.25rem;">💳 Facturación y Método de Pago</h3>
          <p style="font-size:0.85rem; color:var(--muted);">Actualiza tu tarjeta o descarga tus comprobantes PDF en Stripe Billing Portal.</p>
        </div>
        <div style="display:flex; gap:0.65rem; flex-wrap:wrap;">
          <button class="btn btn-primary" onclick="openStripePortal()">🏛️ Abrir Stripe Billing Portal</button>
          <a href="/pricing" class="btn btn-emerald">⬆️ Cambiar Plan / Comprar Tokens</a>
          <button class="btn btn-danger" onclick="cancelMyPlan()">Cancelar Suscripción</button>
        </div>
      </div>

      <div class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:1rem; flex-wrap:wrap; gap:0.5rem;">
          <h3>🔑 Mis Claves de API</h3>
          <button class="btn btn-outline" onclick="createNewKey()">+ Generar Nueva API Key</button>
        </div>
        <div id="keysList" style="display:flex; flex-direction:column; gap:0.5rem;"></div>
      </div>

      <div class="card">
        <h3 style="margin-bottom:1rem;">🧾 Historial de Facturas</h3>
        <div id="invoicesList" style="display:flex; flex-direction:column; gap:0.5rem;"></div>
      </div>
    </div>
  </div>

  <script>
    let activeKey = sessionStorage.getItem('tgpt_customer_api_key') || '';
    let activeProfile = null;

    function getHeaders() {
      return { 'Content-Type': 'application/json', 'X-API-Key': activeKey };
    }

    async function loginWithKey() {
      const k = document.getElementById('apiKeyInput').value.trim();
      if (!k) return;
      activeKey = k;
      sessionStorage.setItem('tgpt_customer_api_key', k);
      await loadPortal();
    }

    function logoutKey() {
      activeKey = '';
      sessionStorage.removeItem('tgpt_customer_api_key');
      document.getElementById('portalBody').style.display = 'none';
      document.getElementById('authCard').style.display = 'block';
      document.getElementById('logoutBtn').style.display = 'none';
    }

    async function loadPortal() {
      const err = document.getElementById('authErr');
      err.style.display = 'none';
      if (!activeKey) return;
      try {
        const res = await fetch('/api/v1/cloud/subscription/me', { headers: getHeaders() });
        const data = await res.json();
        if (!res.ok || !data.success) {
          throw new Error(data.detail || 'API Key inválida');
        }
        activeProfile = data.subscription;
        document.getElementById('authCard').style.display = 'none';
        document.getElementById('portalBody').style.display = 'flex';
        document.getElementById('logoutBtn').style.display = 'inline-flex';

        const m = activeProfile.metrics || {};
        document.getElementById('pTier').textContent = activeProfile.tier_name || activeProfile.tier.toUpperCase();
        document.getElementById('pStatus').textContent = `Estado: ${(activeProfile.status || 'active').toUpperCase()}`;
        document.getElementById('pTokens').textContent = `${(m.tokens_consumed_today || 0).toLocaleString()} / ${(m.daily_token_limit || 0).toLocaleString()}`;
        document.getElementById('pExtraTokens').textContent = `Extra Top-Up: ${(m.purchased_tokens_balance || 0).toLocaleString()} tokens`;
        document.getElementById('pBilled').textContent = `$${Number(activeProfile.total_billed_usd || 0).toFixed(2)} USD`;
        document.getElementById('pNextDate').textContent = activeProfile.next_billing_date ? ('Próx. cobro: ' + activeProfile.next_billing_date.slice(0, 10)) : '';

        document.getElementById('keysList').innerHTML = (activeProfile.api_keys || []).map(k => `
          <div class="code-box" style="display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
            <span>${k}</span>
            <button class="btn btn-outline" style="padding:0.3rem 0.65rem;" onclick="navigator.clipboard.writeText('${k}')">Copiar</button>
          </div>
        `).join('') || '<p style="color:var(--muted);">Sin claves registradas.</p>';

        document.getElementById('invoicesList').innerHTML = (activeProfile.invoices || []).map(inv => `
          <div style="display:flex; justify-content:space-between; align-items:center; padding:0.75rem; background:rgba(0,0,0,0.3); border-radius:10px; border:1px solid var(--border); flex-wrap:wrap; gap:0.5rem;">
            <div>
              <strong>${inv.invoice_id}</strong> — ${inv.description || inv.tier_id}
              <div style="font-size:0.78rem; color:var(--muted);">${inv.created_at || ''} • ${inv.payment_method}</div>
            </div>
            <div style="display:flex; align-items:center; gap:0.75rem;">
              <strong style="color:#34d399;">$${Number(inv.amount_usd || 0).toFixed(2)} USD (${(inv.status || 'paid').toUpperCase()})</strong>
              <button class="btn btn-outline" style="padding:0.3rem 0.65rem; font-size:0.78rem;" onclick="viewReceipt('${inv.invoice_id}')">Recibo</button>
            </div>
          </div>
        `).join('') || '<p style="color:var(--muted);">No hay facturas registradas todavía.</p>';
      } catch (e) {
        err.textContent = e.message;
        err.style.display = 'block';
        sessionStorage.removeItem('tgpt_customer_api_key');
      }
    }

    async function viewReceipt(invoiceId) {
      if (!activeProfile) return;
      const res = await fetch('/api/v1/cloud/billing/invoices/' + encodeURIComponent(invoiceId) + '/receipt?user_id=' + encodeURIComponent(activeProfile.user_id), {
        headers: getHeaders(),
      });
      if (!res.ok) {
        alert('No se pudo cargar el recibo.');
        return;
      }
      const txt = await res.text();
      const w = window.open('', '_blank', 'width=640,height=520');
      if (w) {
        w.document.write('<pre style="font-family:monospace;padding:24px;background:#0b1020;color:#e2e8f0;">' + txt.replace(/</g, '&lt;') + '</pre>');
      }
    }

    async function openStripePortal() {
      if (!activeProfile) return;
      const res = await fetch('/api/v1/cloud/billing/portal-session', {
        method: 'POST',
        headers: getHeaders(),
        body: JSON.stringify({ user_id: activeProfile.user_id, return_url: window.location.href }),
      });
      const data = await res.json();
      if (!res.ok) {
        alert(data.detail || 'No se pudo abrir el portal de Stripe.');
        return;
      }
      if (data.portal_url) window.open(data.portal_url, '_blank');
    }

    async function createNewKey() {
      if (!activeProfile) return;
      const res = await fetch('/api/v1/cloud/subscription/generate-key?user_id=' + encodeURIComponent(activeProfile.user_id), {
        method: 'POST',
        headers: getHeaders(),
      });
      const data = await res.json();
      if (!res.ok) {
        alert(data.detail || 'No se pudo crear la clave.');
        return;
      }
      await loadPortal();
    }

    async function cancelMyPlan() {
      if (!activeProfile) return;
      if (!confirm('¿Seguro que deseas cancelar tu suscripción?')) return;
      const res = await fetch('/api/v1/cloud/subscription/cancel', {
        method: 'POST',
        headers: getHeaders(),
        body: JSON.stringify({ user_id: activeProfile.user_id, reason: 'Cancelado desde Portal de Cliente' }),
      });
      const data = await res.json();
      if (!res.ok) {
        alert(data.detail || 'Error al cancelar.');
        return;
      }
      alert(data.message || 'Suscripción cancelada.');
      await loadPortal();
    }

    if (activeKey) loadPortal();
  </script>
</body>
</html>
"""


__all__ = [
    "get_pricing_html",
    "get_checkout_success_html",
    "get_checkout_cancel_html",
    "get_customer_portal_html",
]
