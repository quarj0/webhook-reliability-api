(() => {
  const origin = new URL(document.currentScript.src).origin;
  if (customElements.get("customer-webhooks")) return;

  class CustomerWebhooks extends HTMLElement {
    #token = "";
    #root = this.attachShadow({mode:"open"});
    #timer;
    #busy = false;
    #data;
    #connected = false;

    connectedCallback() {
      if (this.#connected) return;
      this.#connected = true;
      const hosted = location.origin === origin && /^\/portal\/?$/.test(location.pathname);
      if (hosted) {
        this.#token = location.hash.slice(1);
        history.replaceState(null, "", location.pathname);
      } else {
        this.#token = this.getAttribute("session") || "";
        this.removeAttribute("session");
      }
      this.#root.innerHTML = `<style>
        :host{display:block;font:14px/1.5 system-ui,sans-serif;color:#fafafa;--accent:#6366f1}
        section{background:#111113;border:1px solid #27272a;border-radius:14px;padding:clamp(16px,4vw,28px);border-top:3px solid var(--accent)}
        header,button,footer{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
        h1{font-size:20px;overflow-wrap:anywhere;margin:0}h2{font-size:14px;margin:24px 0 8px}
        p,small{color:#a1a1aa;overflow-wrap:anywhere}img{height:36px;max-width:128px;object-fit:contain}
        button{font:inherit;border:1px solid #3f3f46;background:#09090b;color:inherit;padding:10px 14px;border-radius:8px;cursor:pointer}
        button:hover,button[aria-pressed=true]{border-color:var(--accent)}
        button:disabled{cursor:default;opacity:.6}button:focus-visible{outline:2px solid white}
        #events{display:grid;gap:8px}#events button{justify-content:space-between;overflow-wrap:anywhere;text-align:left}
        [aria-pressed=true] span{color:#34d399}footer{margin-top:24px;border-top:1px solid #27272a;padding-top:18px;justify-content:space-between}
        #test{background:var(--accent);font-weight:600}#status{margin-bottom:0;color:#d4d4d8}
      </style><section><header><img hidden alt=""><h1>Webhook preferences</h1></header>
      <div hidden id="body"><p id="receiver"></p><h2>Event subscriptions</h2><div id="events"></div>
      <footer><button id="test">Send test event</button><small id="expires"></small></footer>
      <small>This sends one signed test to the configured receiver.</small></div>
      <p role="status" id="status">Loading preferences…</p></section>`;
      this.#get("#test").onclick = () => this.#request({action:"test"});
      this.#request({action:"read"});
    }
    #get(selector) {return this.#root.querySelector(selector);}
    #expire() {
      this.#token="";
      this.#data=null;
      this.#get("#body").hidden=true;
      this.#get("#status").textContent="This link is unavailable or expired. Request a new link.";
    }
    async #request(body) {
      if(this.#busy)return;
      if(!/^[\w-]{43}$/.test(this.#token))return this.#expire();
      this.#busy=true;
      const status=this.#get("#status");
      this.#root.querySelectorAll("button").forEach(button=>button.disabled=true);
      status.textContent=body.action==="read"?"Loading preferences…":"Updating…";
      try {
        const response=await fetch(origin+"/api/customer-portal",{
          method:"POST",credentials:"omit",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer",
          headers:{"Content-Type":"application/json","X-Portal-Session":this.#token},
          body:JSON.stringify(body),signal:AbortSignal.timeout(15000)
        });
        if([401,403,404].includes(response.status))return this.#expire();
        const data=await response.json();
        if(!response.ok){
          status.textContent=response.status===429?"Limit reached. Try again later.":
            data.detail||"Could not confirm the update. Please try again.";
          return;
        }
        if(!this.#token||Date.parse(data.expires)<=Date.now())return this.#expire();
        this.#data=data;
        clearTimeout(this.#timer);
        this.#timer=setTimeout(()=>this.#expire(),Date.parse(data.expires)-Date.now());
        this.#get("h1").textContent=data.brand.name;
        const logo=this.#get("img");
        logo.hidden=!data.brand.logo;
        if(data.brand.logo)logo.src=data.brand.logo;
        this.style.setProperty("--accent",data.brand.accent);
        const rgb=data.brand.accent.slice(1).match(/../g).map(v=>parseInt(v,16)/255)
          .map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
        this.#get("#test").style.color=rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722>.179?"black":"white";
        this.#get("#body").hidden=false;
        this.#get("#receiver").textContent="Receiving host · "+data.receiver;
        this.#get("#expires").textContent="Expires "+new Date(data.expires).toLocaleTimeString();
        const events=this.#get("#events");
        events.replaceChildren();
        if(!data.subscriptions.length)events.textContent="No editable subscriptions for this receiver.";
        for(const row of data.subscriptions){
          const button=document.createElement("button");
          button.setAttribute("aria-pressed",String(row.enabled));
          const state=document.createElement("span");
          state.textContent=row.enabled?"Subscribed":"Off";
          button.append(row.event,state);
          button.onclick=()=>this.#request({action:"toggle",id:row.id,enabled:!row.enabled});
          events.append(button);
        }
        status.textContent=body.action==="toggle"?"Saved. Delivery settings may take a moment to update.":"";
        if(data.receipt)status.textContent+=" Test accepted · "+data.receipt;
      }catch{status.textContent="Connection interrupted. Try again.";}
      finally{
        this.#busy=false;
        this.#root.querySelectorAll("button").forEach(button=>button.disabled=false);
        this.#get("#test").disabled=Boolean(this.#data?.receipt);
        if(!this.#data&&this.#token){
          const retry=document.createElement("button");
          retry.textContent="Retry";
          retry.onclick=()=>this.#request({action:"read"});
          status.append(retry);
        }
      }
    }
  }
  customElements.define("customer-webhooks",CustomerWebhooks);
})();
