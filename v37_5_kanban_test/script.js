const STORAGE_KEY="flowboard-tasks-v1";
const PEOPLE={
  olivia:{name:"Olivia Carter",initials:"OC",color:"indigo"},
  marcus:{name:"Marcus Lee",initials:"ML",color:"blue"},
  sophia:{name:"Sophia Kim",initials:"SK",color:"pink"},
  ethan:{name:"Ethan Wright",initials:"EW",color:"green"},
  ava:{name:"Ava Patel",initials:"AP",color:"orange"},
  noah:{name:"Noah Williams",initials:"NW",color:"purple"}
};
const seed=[
 {id:"t1",title:"Audit current website experience",description:"Review analytics, customer feedback, and the existing information architecture.",priority:"high",assignee:"olivia",due:"2025-06-06",status:"backlog"},
 {id:"t2",title:"Define project success metrics",description:"Align the team on measurable outcomes for the redesign launch.",priority:"medium",assignee:"marcus",due:"2025-06-10",status:"backlog"},
 {id:"t3",title:"Create responsive navigation",description:"Explore navigation patterns and produce responsive states for all breakpoints.",priority:"critical",assignee:"sophia",due:"2025-05-30",status:"todo"},
 {id:"t4",title:"Finalize visual direction",description:"Document the selected type scale, colors, and visual principles.",priority:"high",assignee:"olivia",due:"2025-06-03",status:"todo"},
 {id:"t5",title:"Design homepage hero",description:"Create polished hero concepts that communicate the new positioning.",priority:"high",assignee:"sophia",due:"2025-06-04",status:"progress"},
 {id:"t6",title:"Build component library",description:"Turn approved patterns into reusable, accessible interface components.",priority:"medium",assignee:"ethan",due:"2025-06-12",status:"progress"},
 {id:"t7",title:"Review mobile prototypes",description:"Walk through mobile flows with product and engineering stakeholders.",priority:"medium",assignee:"marcus",due:"2025-06-02",status:"review"},
 {id:"t8",title:"Set up research repository",description:"Organize interview notes, recordings, and key opportunity areas.",priority:"low",assignee:"ava",due:"2025-05-28",status:"done"},
 {id:"t9",title:"Stakeholder kickoff workshop",description:"Align stakeholders on scope, timeline, and ways of working.",priority:"low",assignee:"olivia",due:"2025-05-23",status:"done"}
];
let tasks=load(), draggedId=null, deleteId=null;
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
function load(){try{const x=JSON.parse(localStorage.getItem(STORAGE_KEY));return Array.isArray(x)?x.map(t=>({...t,priority:t.priority==="urgent"?"critical":t.priority})):structuredClone(seed)}catch(e){return seed.map(x=>({...x}))}}
function save(){localStorage.setItem(STORAGE_KEY,JSON.stringify(tasks))}
function dateLabel(value){if(!value)return"—";const d=new Date(value+"T00:00:00"), now=new Date();now.setHours(0,0,0,0);const label=d.toLocaleDateString(undefined,{month:"short",day:"numeric"});return d<now?`Overdue · ${label}`:label}
function avatar(person){const p=PEOPLE[person]||{name:"Unassigned",initials:"?",color:"gray"};return `<span class="avatar avatar-${p.color}" title="${p.name}">${p.initials}</span>`}
function filtered(){const q=$("#searchInput").value.trim().toLowerCase(), p=$("#priorityFilter").value,a=$("#assigneeFilter").value,s=$("#statusFilter").value;return tasks.filter(t=>(!q||(t.title+" "+(t.description||"")).toLowerCase().includes(q))&&(p==="all"||t.priority===p)&&(a==="all"||t.assignee===a)&&(s==="all"||t.status===s))}
function render(){
  const visible=filtered(), counts={backlog:0,todo:0,progress:0,review:0,done:0};
  visible.forEach(t=>counts[t.status]++);
  $$(".kanban-column").forEach(col=>{const status=col.dataset.status,list=col.querySelector(".task-list");list.innerHTML="";col.querySelector(".column-count").textContent=counts[status];const items=visible.filter(t=>t.status===status);if(!items.length)list.innerHTML=`<div class="empty-state">${tasks.length?"No matching tasks":"No tasks yet"}</div>`;items.forEach(t=>list.appendChild(card(t)))});
  $("#totalCount").textContent=tasks.length;$("#progressCount").textContent=tasks.filter(t=>t.status==="progress").length;$("#completedCount").textContent=tasks.filter(t=>t.status==="done").length;
  $("#clearFilters").classList.toggle("visible",$("#searchInput").value||$("#priorityFilter").value!=="all"||$("#assigneeFilter").value!=="all"||$("#statusFilter").value!=="all");
}
function card(t){
  const el=document.createElement("article");el.className="task-card";el.draggable=true;el.dataset.id=t.id;el.setAttribute("tabindex","0");el.setAttribute("aria-label",`${t.title}, ${t.priority} priority`);
  const p=PEOPLE[t.assignee]||{name:"Unassigned"};const overdue=t.due&&new Date(t.due+"T00:00:00")<new Date(new Date().toDateString());
  el.innerHTML=`<span class="priority ${t.priority}">${t.priority}</span><h3></h3>${t.description?'<p></p>':""}<div class="task-meta">${avatar(t.assignee)}<span class="due ${overdue?"overdue":""}">${dateLabel(t.due)}</span></div>`;
  el.querySelector("h3").textContent=t.title;if(t.description)el.querySelector("p").textContent=t.description;
  el.addEventListener("click",()=>openTask(t));el.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();openTask(t)}});
  el.addEventListener("dragstart",e=>{draggedId=t.id;el.classList.add("dragging");e.dataTransfer.effectAllowed="move";e.dataTransfer.setData("text/plain",t.id)});
  el.addEventListener("dragend",()=>{draggedId=null;el.classList.remove("dragging");$$(".kanban-column").forEach(x=>x.classList.remove("drag-over"))});
  return el;
}
function fillPeople(){
  const options=Object.entries(PEOPLE).map(([id,p])=>`<option value="${id}">${p.name}</option>`).join("");
  $("#taskAssignee").innerHTML=options;$("#assigneeFilter").innerHTML='<option value="all">All assignees</option>'+options;
}
function openTask(t=null,status="todo"){
  $("#modalTitle").textContent=t?"Edit task":"Create a task";$("#taskId").value=t?.id||"";$("#taskTitle").value=t?.title||"";$("#taskDescription").value=t?.description||"";$("#taskPriority").value=t?.priority||"medium";$("#taskStatus").value=t?.status||status;$("#taskAssignee").value=t?.assignee||"olivia";$("#taskDue").value=t?.due||"";
  $("#taskCategory").value=t?.category||"";$("#taskModal").showModal();setTimeout(()=>$("#taskTitle").focus(),50);
}
function closeDialogs(){$$("dialog").forEach(d=>d.close())}
function toast(message,success=true){const el=document.createElement("div");el.className="toast"+(success?" success":"");el.textContent=message;$("#toastRegion").appendChild(el);setTimeout(()=>el.remove(),3000)}
$("#taskForm").addEventListener("submit",e=>{e.preventDefault();const id=$("#taskId").value,data={id:id||"t"+Date.now(),title:$("#taskTitle").value.trim(),description:$("#taskDescription").value.trim(),priority:$("#taskPriority").value,status:$("#taskStatus").value,assignee:$("#taskAssignee").value,category:$("#taskCategory").value.trim(),due:$("#taskDue").value};if(!data.title){$("#taskTitle").focus();return}const index=tasks.findIndex(t=>t.id===id);if(index<0)tasks.push(data);else tasks[index]=data;save();render();closeDialogs();toast(index<0?"Task created":"Task updated")});
$$("[data-close-modal]").forEach(b=>b.addEventListener("click",closeDialogs));
$("#addTaskButton").addEventListener("click",()=>openTask());
$$(".quick-add").forEach(b=>b.addEventListener("click",()=>openTask(null,b.dataset.addStatus)));
$("#confirmDelete").addEventListener("click",()=>{if(deleteId){tasks=tasks.filter(t=>t.id!==deleteId);save();render();deleteId=null;closeDialogs();toast("Task deleted")}}); 
function addDeleteButton(){if($("#deleteTask"))return;const b=document.createElement("button");b.id="deleteTask";b.className="danger-button";b.type="button";b.textContent="Delete";b.addEventListener("click",()=>{deleteId=$("#taskId").value;$("#taskModal").close();$("#confirmModal").showModal()});$("#taskForm .modal-footer").prepend(b)}
addDeleteButton();
["searchInput","priorityFilter","assigneeFilter","statusFilter"].forEach(id=>$("#"+id).addEventListener(id==="searchInput"?"input":"change",render));
$("#clearFilters").addEventListener("click",()=>{$("#searchInput").value="";["priorityFilter","assigneeFilter","statusFilter"].forEach(id=>$("#"+id).value="all");render()});
$("#resetDemo").addEventListener("click",()=>{if(confirm("Reset the board to the original demo data?")){tasks=seed.map(x=>({...x}));save();render();toast("Demo data restored")}});
$$(".kanban-column").forEach(col=>{col.addEventListener("dragover",e=>{e.preventDefault();col.classList.add("drag-over")});col.addEventListener("dragleave",e=>{if(!col.contains(e.relatedTarget))col.classList.remove("drag-over")});col.addEventListener("drop",e=>{e.preventDefault();const id=e.dataTransfer.getData("text/plain")||draggedId,t=tasks.find(x=>x.id===id);if(t&&t.status!==col.dataset.status){t.status=col.dataset.status;save();render();toast("Task moved")}col.classList.remove("drag-over")})});
$("#sidebarToggle").addEventListener("click",()=>$("#sidebar").classList.toggle("collapsed"));
$("#mobileMenu").addEventListener("click",()=>$("#sidebar").classList.add("open"));
document.addEventListener("click",e=>{if(window.innerWidth<=760&&!$("#sidebar").contains(e.target)&&!$("#mobileMenu").contains(e.target))$("#sidebar").classList.remove("open")});
document.addEventListener("keydown",e=>{if(e.key==="Escape")closeDialogs()});
fillPeople();render();