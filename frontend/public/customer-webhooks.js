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
    #selected = "";
    #pendingCreate;
    #definitiveFailure = false;
    #historyPage = 1;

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
      <div hidden id="body"><p id="receiver"></p><h2>Primary endpoint subscriptions</h2><div id="events"></div>
      <footer><button id="test">Send test event</button><small id="expires"></small></footer>
      <small>This sends one signed test to the configured receiver.</small>
      <div id="self"></div><div id="secret"></div></div>
      <p role="status" id="status">Loading preferences…</p></section>`;
      this.#get("#test").onclick = () => this.#request({action:"test"});
      this.#request({action:"read"});
    }
    #get(selector) {return this.#root.querySelector(selector);}
    #el(tag, text, parent) {
      const el=document.createElement(tag);
      if(text!==null)el.textContent=text;
      if(parent)parent.append(el);
      return el;
    }
    async #action(body) {
      if(this.#busy||!this.#token)return null;
      this.#busy=true;
      this.#definitiveFailure=false;
      const status=this.#get("#status");
      status.textContent="Working…";
      try {
        const response=await fetch(origin+"/api/customer-portal",{
          method:"POST",credentials:"omit",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer",
          headers:{"Content-Type":"application/json","X-Portal-Session":this.#token},
          body:JSON.stringify(body),signal:AbortSignal.timeout(15000)
        });
        if([401,403,404].includes(response.status)){this.#expire();return null;}
        const data=await response.json();
        if(!response.ok){
          this.#definitiveFailure=[400,409,422].includes(response.status);
          status.textContent=data.detail||"Could not confirm the action. Try again.";return null;
        }
        status.textContent="";
        return data;
      }catch{status.textContent="Action unconfirmed. Retry the same request or refresh.";return null;}
      finally{this.#busy=false;}
    }
    #showSecret(secret) {
      if(!secret)return;
      const box=this.#get("#secret");box.replaceChildren();
      this.#el("p","New signing secret. Copy it now and update the receiver; it is not shown again.",box);
      const input=this.#el("input",null,box);input.readOnly=true;input.value=secret;
      input.setAttribute("aria-label","New signing secret");
      const copy=this.#el("button","Copy secret",box);
      copy.onclick=async()=>{try{await navigator.clipboard.writeText(secret);}catch{input.focus();input.select();}};
      const clear=this.#el("button","Dismiss secret",box);
      clear.onclick=()=>box.replaceChildren();
    }
    #renderSelf(data) {
      const box=this.#get("#self");box.replaceChildren();
      const caps=data.capabilities||[], endpoints=data.endpoints||[];
      if(!caps.length||!endpoints.length)return;
      if(!endpoints.some(e=>e.id===this.#selected))this.#selected=data.destination;
      const heading=this.#el("h2","Endpoints",box);
      const select=this.#el("select",null,box);
      select.setAttribute("aria-label","Customer endpoint");
      for(const ep of endpoints){const option=this.#el("option",ep.name,select);option.value=ep.id;}
      select.value=this.#selected;
      select.onchange=()=>{this.#selected=select.value;this.#historyPage=1;this.#renderSelf(data);};
      const ep=endpoints.find(e=>e.id===this.#selected);
      if(!ep)return;
      if(caps.includes("history")){
        this.#el("h2","Delivery history",box);
        const history=this.#el("div",null,box);
        const load=async page=>{
          const result=await this.#action({action:"history",destination:ep.id,page});
          if(!result)return;
          this.#historyPage=page;history.replaceChildren();
          for(const row of result.results){
            const line=this.#el("div",row.event_type+" · "+row.status+" · "+row.id,history);
            const detail=this.#el("button","View attempts",line);
            detail.onclick=async()=>{
              const result=await this.#action({action:"history_detail",destination:ep.id,event:row.id});
              if(!result)return;
              const attempts=this.#el("div",null,line);
              attempts.textContent=result.attempts.length
                ?result.attempts.map(a=>"Attempt "+a.attempt_number+" · HTTP "+(a.status_code??"—")
                  +" · "+(a.duration_ms??"—")+" ms").join(" | ")
                :"No attempts recorded.";
              detail.disabled=true;
            };
            if(caps.includes("replay")&&["delivered","failed"].includes(row.status)){
              const button=this.#el("button","Replay",line);
              button.onclick=async()=>{
                if(!confirm("Replay this delivery? It uses event allowance."))return;
                const receipt=await this.#action({action:"replay",destination:ep.id,event:row.id});
                if(receipt)this.#get("#status").textContent="Replay accepted · "+receipt.id;
              };
            }
          }
          if(!result.results.length)this.#el("p","No deliveries yet.",history);
          const prev=this.#el("button","‹",history);prev.setAttribute("aria-label","Previous deliveries");
          prev.disabled=!result.has_previous;prev.onclick=()=>load(page-1);
          this.#el("span"," Page "+page+" ",history);
          const next=this.#el("button","›",history);next.setAttribute("aria-label","Next deliveries");
          next.disabled=!result.has_next;next.onclick=()=>load(page+1);
        };
        const refresh=this.#el("button","Load deliveries",history);
        refresh.onclick=()=>load(1);
      }
      if(caps.includes("manage_endpoints")){
        this.#el("h2","Manage endpoint",box);
        const name=this.#el("input",null,box);name.value=ep.name;name.setAttribute("aria-label","Endpoint name");
        const url=this.#el("input",null,box);url.type="url";url.value=ep.url;url.setAttribute("aria-label","Endpoint URL");
        const save=this.#el("button","Save endpoint",box);
        save.onclick=async()=>{
          if(url.value!==ep.url&&!confirm("Changing the URL rotates its signing secret. Continue?"))return;
          const result=await this.#action({action:"endpoint_update",destination:ep.id,revision:ep.revision,
            name:name.value,url:url.value});
          if(result){this.#showSecret(result.signing_secret);await this.#request({action:"read"});}
        };
        const rotate=this.#el("button","Rotate signing secret",box);
        rotate.onclick=async()=>{
          if(!confirm("Rotate this signing secret? Update the receiver immediately."))return;
          const result=await this.#action({action:"endpoint_rotate",destination:ep.id,revision:ep.revision});
          if(result){this.#showSecret(result.signing_secret);await this.#request({action:"read"});}
        };
        for(const route of ep.subscriptions||[]){
          const label=this.#el("label",null,box);
          const check=this.#el("input",null,label);check.type="checkbox";check.checked=route.enabled;
          label.append(" "+route.event);
          check.onchange=async()=>{
            const result=await this.#action({action:"endpoint_toggle",destination:ep.id,route:route.id,enabled:check.checked});
            if(result)await this.#request({action:"read"});else check.checked=route.enabled;
          };
        }
        this.#el("h2","Create endpoint",box);
        const newName=this.#el("input",null,box);newName.placeholder="Endpoint name";
        const newUrl=this.#el("input",null,box);newUrl.type="url";newUrl.placeholder="https://receiver.example.com";
        const chosen=new Set();
        for(const route of data.subscriptions||[]){
          const label=this.#el("label",null,box);
          const check=this.#el("input",null,label);check.type="checkbox";
          label.append(" Include "+route.event);
          check.onchange=()=>check.checked?chosen.add(route.id):chosen.delete(route.id);
        }
        const create=this.#el("button","Create endpoint",box);
        create.onclick=async()=>{
          if(!this.#pendingCreate){
            if(!newName.value||!newUrl.value||!chosen.size)return;
            this.#pendingCreate={action:"endpoint_create",request_id:crypto.randomUUID(),
              name:newName.value,url:newUrl.value,routes:[...chosen]};
          }
          const result=await this.#action(this.#pendingCreate);
          if(result){
            this.#pendingCreate=undefined;this.#selected=result.destination;
            this.#showSecret(result.signing_secret);await this.#request({action:"read"});
            if(result.existing)this.#get("#status").textContent="Endpoint already created. Rotate its secret if the original response was lost.";
          }else if(this.#definitiveFailure){
            this.#pendingCreate=undefined;create.textContent="Create endpoint";
          }else create.textContent="Retry same creation";
        };
      }
    }
    #expire() {
      this.#token="";
      this.#data=null;
      this.#get("#secret").replaceChildren();
      this.#get("#self").replaceChildren();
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
        this.#renderSelf(data);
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
