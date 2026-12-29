"use strict";
const $ = (id) => document.getElementById(id);
const token = location.pathname.split("/")[1];
const base = "/" + token + "/";
let state, interval, locale="en", catalogues={}, languageLabels={}, audioBusy=false;
const settingsInputs = new Map();
const staticTexts=[];
const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
while(walker.nextNode()){const n=walker.currentNode;if(n.nodeValue.trim())staticTexts.push([n,n.nodeValue]);}
function t(text){return catalogues[locale]?.[text]||text;}
function localizeStatic(){
  document.documentElement.lang=locale;
  for(const [n,original] of staticTexts){if(n.isConnected)n.nodeValue=original.replace(original.trim(),t(original.trim()));}
}
const options = [
  ["voice","Offline voice","Natural Kokoro speech and Whisper recognition",true],
  ["desktop","Desktop overlay","Animated listening and speaking subtitles",true],
  ["automation","Visible desktop control","Keyboard, mouse and local screen recognition",true],
  ["wake","Wake phrase","Listen for the optional wake word",false],
  ["piper","Piper fallback","An additional offline speaking voice",false],
  ["pull_models","Download selected AI models","Reuse local Ollama assets when available",true],
  ["download_voice","Prepare voice assets","Download the selected speech models",true],
  ["shortcut","Application shortcut","Add Forge to your application menu",true],
  ["startup","Start with system","Launch Forge when you sign in",false]
];
function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = t(text);
  if (className) el.className = className;
  return el;
}
function showError(value) { $("error").textContent = value ? t(value) : ""; $("error").hidden = !value; }
async function api(route, payload) {
  const init = payload === undefined ? {} : {method:"POST",headers:{"Content-Type":"application/json","X-Forge-Token":token},body:JSON.stringify(payload)};
  const result = await fetch(base + "api/" + route, init);
  const value = await result.json();
  if (!result.ok) throw Error(value.error || "Request failed");
  return value;
}
function link(title, id) {
  const a = node("a",title); a.href = "#" + id; $("navigation").append(a);
}
function makeField(field) {
  const wrapper = node("div",undefined,"field" + (field.type === "checkbox" ? " checkfield" : ""));
  const id = "setting-" + field.key;
  const label = node("label",field.label); label.htmlFor = id;
  const input = field.choices.length ? node("select") : node("input");
  input.id = id; input.name = field.key;
  if (field.choices.length) {
    for (const choice of field.choices) {
      const localized = ["interface_language","conversation_language","voice_stt_language"].includes(field.key);
      const label = localized ? languageLabels[choice] || (choice==="auto" ? "Automatic detection" : choice==="preferred" ? "Follow conversation language" : choice) : field.key==="voice_nepali_recognizer" ? ({auto:"Automatic detection",ratna:"Ratna (Ampixa Labs)",whisper:"Whisper"}[choice]||choice) : choice;
      const o=node("option",label);o.value=choice;input.append(o);
    }
  } else input.type = field.type;
  if (field.type === "checkbox") input.checked = field.value;
  else input.value = field.value ?? "";
  if (field.type === "password") input.placeholder = t(field.configured ? "Saved value (leave blank to keep)" : "Optional");
  if (field.type === "password" && field.value===null) input.dataset.clear="true";
  input.disabled = field.locked;
  wrapper.append(label,input);
  if (field.locked) wrapper.append(node("small","Overridden by the current environment."));
  if (field.type === "password" && field.configured && !field.locked) {
    const clear = node("button","Clear saved value","secondary small");clear.type="button";
    clear.addEventListener("click",()=>{input.value="";input.dataset.clear="true";input.placeholder="Will be cleared";});
    input.addEventListener("input",()=>{delete input.dataset.clear;});
    wrapper.append(clear);
  }
  settingsInputs.set(field.key,input);
  if(field.key==="interface_language") input.addEventListener("change",()=>switchLocale(input.value));
  if(field.key==="conversation_language") input.addEventListener("change",()=>{
    const recognition=settingsInputs.get("voice_stt_language");if(recognition&&!recognition.disabled)recognition.value="preferred";
    const voice=settingsInputs.get("voice_language");if(voice&&!voice.disabled)voice.value="auto";
    const model=settingsInputs.get("voice_stt_model");if(model&&!model.disabled&&input.value!=="en"&&model.value.endsWith(".en"))model.value=model.value.slice(0,-3);
    const engine=settingsInputs.get("voice_tts_engine");if(engine&&!engine.disabled&&input.value==="ne"&&engine.value==="kokoro")engine.value="auto";
  });
  return wrapper;
}
function render(data, languageOverride) {
  locale=languageOverride||data.fields.find(field=>field.key==="interface_language")?.value||"en";
  localizeStatic();
  $("locale").replaceChildren();for(const [code,label] of Object.entries(languageLabels)){const option=node("option",label);option.value=code;$("locale").append(option);}$("locale").value=locale;
  $("locale").disabled=data.mode!=="uninstall"&&Boolean(data.fields.find(field=>field.key==="interface_language")?.locked);
  state = data; settingsInputs.clear(); $("settings").replaceChildren(); $("navigation").replaceChildren();
  const titles = {install:"Install Forge",settings:"Forge settings",uninstall:"Uninstall Forge"};
  $("title").textContent = t(titles[data.mode]); document.title = "Forge · " + t(titles[data.mode]);
  $("intro").textContent = t({install:"Configure your offline assistant and choose its capabilities.",settings:"Manage your local models, audio, desktop access and privacy.",uninstall:"Review the installation and choose how to handle your data."}[data.mode]);
  $("submit").textContent = t({install:"Install Forge",settings:"Save settings",uninstall:"Uninstall Forge"}[data.mode]);
  $("close").textContent=t("Close wizard");$("cancel").textContent=t("Cancel");$("retry").textContent=t("Review settings");
  $("root").value = data.root; $("root").readOnly = data.mode === "settings";
  $("device-label").textContent = data.hardware.os + " · " + data.hardware.architecture;
  $("detected-models").textContent = data.hardware.installed_models.length ? t("Local models:") + " " + data.hardware.installed_models.join(" · ") : t("No running local Ollama model catalog detected.");
  $("metrics").replaceChildren();
  for (const [label,val] of [["RAM",data.hardware.ram_gb ? data.hardware.ram_gb+" GB" : "Unknown"],["CPU",data.hardware.cpu_threads+" threads"],["Storage",data.hardware.free_disk_gb+" GB free"]]) {
    const item=node("div",undefined,"metric");item.append(node("strong",val),node("span",label));$("metrics").append(item);
  }
  $("ollama").hidden = data.mode !== "install" || data.hardware.ollama;
  $("options").hidden = data.mode !== "install"; $("removal").hidden = data.mode !== "uninstall";
  $("inspection").hidden = data.mode !== "uninstall";
  $("profiles").hidden = data.mode === "uninstall";
  link("Device","overview");
  if (data.mode === "install") {
    link("Features","options");$("features").replaceChildren();
    for(const [key,title,desc,checked] of options) {
      const label = node("label",undefined,"option"), input = node("input");
      input.type="checkbox";input.name=key;input.checked=checked;
      const copy=node("span");copy.append(node("strong",title),node("small",desc));label.append(input,copy);$("features").append(label);
    }
  }
  if (data.mode === "uninstall") {
    link("Data retention","removal");
    $("action-hint").textContent=t("Your personal workspaces are preserved.");
    $("data-paths").textContent=data.data_locations.length ? "Recorded data locations: " + data.data_locations.join(" · ") : "Inspect your installation to identify its data locations.";
    $("submit").disabled = !data.data_locations.length;
  } else {
    $("submit").disabled = false;
    link("Model profile","profiles");
    const groups = new Map();
    for (const f of data.fields) {
      if (!groups.has(f.group)) groups.set(f.group,[]);
      groups.get(f.group).push(f);
    }
    for (const [group,fields] of groups) {
      const id=group.toLowerCase().replace(/[^a-z]+/g,"-");
      link(group,id);
      const section=node("section",undefined,"card");section.id=id;
      section.append(node("h2",group));const grid=node("div",undefined,"field-grid");
      for(const field of fields) grid.append(makeField(field));
      section.append(grid);
      if(group==="Languages") {
        const list=node("div",undefined,"language-assets");
        for(const [code,label] of Object.entries(languageLabels)){
          const item=node("div",undefined,"language-asset");item.append(node("span",label),node("small",data.voice_assets?.[code]?"Offline voice ready":"Voice assets not prepared"));list.append(item);
        }
        section.append(list);
      }
      if(group==="Voice and audio" && data.mode==="settings") section.append(audioTestControls());
      $("settings").append(section);
    }
    $("profile").replaceChildren();
    const custom=node("option","Custom");custom.value="custom";$("profile").append(custom);
    for (const [key,label] of Object.entries({starter:"Starter · 0.5B (recommended)",tiny:"Tiny · 1.5B",lightweight:"Lightweight · 3B",balanced:"Balanced · 7B / 3B"})) {
      const option=node("option",label);option.value=key;$("profile").append(option);
    }
    const current=[...Object.keys(data.profiles)].find(key=>data.profiles[key].overrides.FORGE_MODEL_PLAN===settingsInputs.get("model_plan").value);
    $("profile").value=current||"custom";
    const recommendation = data.hardware.ram_gb >= 16 ? " For more complex planning this device may also support Balanced." : data.hardware.ram_gb >= 8 ? " This device may also support the 3B profile." : " Starter is the recommended low-memory profile.";
    $("profile-desc").textContent=current?t(data.profiles[current].description)+t(recommendation):t("Configure model selections below.");
    $("action-hint").textContent=t(data.mode==="install"?"Install into a dedicated user directory.":"Changes apply to new Forge sessions.");
  }
}
function switchLocale(code){
  if(!state||audioBusy||state.running)return;
  const previous=payload();
  const fields=state.fields.map(f=>({...f,value:f.key==="interface_language"?code:Object.hasOwn(previous.settings,f.key)?previous.settings[f.key]:f.value}));
  render({...state,root:previous.root,fields},code);
  for(const [key,checked] of Object.entries(previous.options)){const input=$("features").querySelector('[name="'+key+'"]');if(input)input.checked=checked;}
}
$("locale").addEventListener("change",()=>switchLocale($("locale").value));
function audioTestControls() {
  const panel=node("div",undefined,"audio-test");
  const heading=node("h3","Test audio");
  const detail=node("p","Speak after the Listening status appears. Audio is processed locally and discarded.","muted");
  const mic=node("button","Test microphone","secondary"),speaker=node("button","Test speaker","secondary"),download=node("button","Prepare voice assets","secondary");
  mic.type=speaker.type=download.type="button";
  const buttons=node("div",undefined,"audio-test-buttons");buttons.append(mic,speaker,download);
  const meter=node("progress");meter.max=1;meter.value=0;meter.setAttribute("aria-label","Live audio level");
  const status=node("p","Ready to test audio.","muted");status.setAttribute("role","status");
  async function run(kind) {
    audioBusy=true;mic.disabled=speaker.disabled=download.disabled=true;$("locale").disabled=true;
    try {
      const settings=Object.fromEntries(Object.entries(payload().settings).filter(([key])=>key.startsWith("voice_")||key==="conversation_language"||key==="interface_language"));
      await api("voice-test",{kind,settings});
      for (;;) {
        const update=await api("voice-test");meter.value=update.level;status.textContent=t(update.message);
        if(!update.running) break;
        await new Promise(resolve=>setTimeout(resolve,150));
      }
    } catch(error) {status.textContent=error.message;}
    finally {audioBusy=false;mic.disabled=speaker.disabled=download.disabled=false;$("locale").disabled=Boolean(state.fields.find(field=>field.key==="interface_language")?.locked);meter.value=0;}
  }
  mic.addEventListener("click",()=>run("microphone"));speaker.addEventListener("click",()=>run("speaker"));
  download.addEventListener("click",()=>run("download"));
  panel.append(heading,detail,buttons,meter,status);return panel;
}
$("profile").addEventListener("change",()=>{
  const profile=state.profiles[$("profile").value];
  if(!profile){$("profile-desc").textContent="Configure model selections below.";return;}
  $("profile-desc").textContent=t(profile.description);
  for(const [key,value] of Object.entries(profile.overrides)){const input=settingsInputs.get(key.slice(6).toLowerCase());if(input&&!input.disabled)input.value=value;}
});
$("root").addEventListener("input",()=>{if(state?.mode==="uninstall"){$("submit").disabled=true;$("data-paths").textContent="Inspect this installation before removing its data."; }});
$("inspect").addEventListener("click",async()=>{try{await api("inspect",{root:$("root").value});render(await api("state"));showError("");}catch(error){showError(error.message);}});
document.querySelectorAll('input[name="retention"]').forEach(input => input.addEventListener("change",()=> {
  $("delete-confirm").hidden=document.querySelector('input[name="retention"]:checked').value!=="delete";
}));
function payload() {
  const values={};for(const [key,input] of settingsInputs){if(!input.disabled) values[key]=input.dataset.clear==="true"?null:input.type==="checkbox"?input.checked:input.type==="number"?Number(input.value):input.value;}
  const selected={};for(const [name] of options){const input=$("features").querySelector('[name="'+name+'"]');selected[name]=Boolean(input?.checked);}
  return {root:$("root").value,settings:values,options:selected,delete_data:document.querySelector('input[name="retention"]:checked').value==="delete",confirmation:$("confirmation").value,backup:$("backup").value};
}
async function poll() {
  try {
    const value=await api("state");
    $("messages").textContent=value.messages.join("\n");
    $("messages").scrollTop=$("messages").scrollHeight;
    if (!value.running) {
      clearInterval(interval);$("spinner").hidden=true;$("cancel").hidden=true;$("retry").hidden=false;
      $("progress-title").textContent=t(value.error?"Action needs attention":"Complete");
      $("result").textContent=value.error|| (value.result?.doctor_ok===false?"Installed. Review the reported prerequisites before running Forge.":value.result?.removed?"Forge removal finished.":"Your changes were saved successfully.");
      $("result").className=value.error?"message error":"message";
    }
  } catch(error){clearInterval(interval);showError(error.message);}
}
$("form").addEventListener("submit",async event => {
  event.preventDefault();showError("");
  const data=payload();
  if(data.delete_data && data.confirmation!=="DELETE"){showError("Type DELETE to confirm removal of recorded and learned data.");return;}
  try {
    await api("start",data);$("form").hidden=true;$("progress").hidden=false;$("spinner").hidden=false;
    $("cancel").hidden=state.mode!=="install";$("retry").hidden=true;$("result").textContent="";$("progress-title").textContent=t("Working");
    interval=setInterval(poll,700);poll();
  } catch(error){showError(error.message);}
});
$("cancel").addEventListener("click",async()=>{try{await api("cancel",{});}catch(error){showError(error.message);}});
$("retry").addEventListener("click",()=>{$("progress").hidden=true;$("form").hidden=false;});
$("recheck").addEventListener("click",async()=>{try{await api("recheck",{});const updated=await api("state");$("ollama").hidden=updated.hardware.ollama;$("detected-models").textContent=updated.hardware.installed_models.join(" · ") || "No local models detected.";}catch(error){showError(error.message);}});
$("close").addEventListener("click",async()=>{try{await api("close",{});document.body.textContent="Forge wizard closed. You may close this tab.";}catch(error){showError(error.message);}});
Promise.all([api("state"),api("languages")]).then(([data,languages])=>{catalogues=languages.catalogues;languageLabels=languages.labels;render(data);}).catch(error=>showError(error.message));
