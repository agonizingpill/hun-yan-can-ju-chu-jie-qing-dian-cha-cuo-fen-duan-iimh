import {el} from '../dom.js';
import {recount} from '../banquet-api.js';
import {desk,fields,recountState,segments} from '../custody-state.js';
import {action,input,mayWrite} from '../forms.js';
import {status,titleBlock} from '../widgets.js';
import {pill} from '../components/pill.js';
import {portion} from '../components/portion.js';
import {probability} from '../components/probability.js';

function ticketCard(ticket) {
  const headline={queued:'在等换人复点，读数交回后才可重算签入。',claimed:'复点员已领走，正在独立清点。',
    recorded:'复点读数已入账，按此读数重算后再签入。',signed:'复点读数已用于签入，本单完结。'};
  const card=el('article',{class:'ticket'},el('h3',{},ticket.code+' · '+ticket.table_code+' · '+(ticket.case_code||ticket.placement_code)),
    pill(recountState,ticket.state),
    el('p',{},headline[ticket.state]||''),
    el('p',{class:'mono'},'票差 '+Number(ticket.priority_gap).toFixed(3)+' · 原读数人 '+ticket.source_by));
  if(ticket.state==='recorded'||ticket.state==='signed') {
    card.append(portion([ticket.outbound_count,ticket.table_count,ticket.return_count]),
      el('p',{},'复点读数 '+ticket.table_count+' / '+ticket.return_count+' · '+segments[ticket.first_segment]),
      ticket.first_votes?probability(ticket.first_votes):null,
      ticket.state==='signed'?el('p',{},'已于清点单 '+ticket.signed_frame+' 签入。')
        :el('p',{},ticket.can_sign?'已按复点读数重算，可在分段清点页签入。':'旧建议已失效，须按复点读数重算后再签入。'));
  }
  return card;
}

export async function recountTasks(root,role) {
  const board=el('section',{class:'ledger'});
  const panel=el('section',{class:'action'});
  async function load(message) {
    const data=await recount.board();
    const active=data.tickets.find(item=>item.code===desk.recount)
      ||data.tickets.find(item=>item.available)||data.tickets[0];
    if(active) desk.recount=active.code;
    board.replaceChildren(el('h2',{},'盲复点看板'),...data.tickets.map(ticket=>ticketCard(ticket)));
    if(!data.tickets.length) board.append(status('没有待复点的缺件箱。票差出现后这里会开单。'));
    draw(active,message);
    function draw(ticket,note) {
      panel.replaceChildren(el('h2',{},'领单与交读数'),note?status(note,'ok'):null);
      if(!ticket) {panel.append(status('暂无可办理的复点单。'));return;}
      panel.append(el('p',{class:'callout'},ticket.code+' · '+ticket.table_code
        +(data.claimed?' · 当前在外 '+data.claimed:' · 无复点单在外')),
        pill(recountState,ticket.state));
      if(!mayWrite(role)) {panel.append(status('只读访客可查看复点进度，不能领单。'));return;}
      if(ticket.state==='queued') {
        if(data.claimed) {
          panel.append(status('已有复点单 '+data.claimed+' 在外，等它交回读数后才能领这张。'));
          return;
        }
        if(!ticket.available) {
          panel.append(status('票差更小的箱还没派，按票差从小到大领单。'));
          return;
        }
        panel.append(action('claim',[],'领取复点单',async()=>{
          const claimed=await recount.claim(ticket.code);
          desk.recount=claimed.code;
          await load('已领取 '+claimed.code+'，读数交回前原读数保持隐藏。');
        }));
        return;
      }
      if(ticket.state==='claimed') {
        if(ticket.claimed_by!==currentUser()) {
          panel.append(status('该单由 '+ticket.claimed_by+' 领取，其他人不能交读数。'));
          return;
        }
        panel.append(action('reading',[
          el('div',{class:'fields'},input('table_count','席间实数',{type:'number',min:'0',max:'36',value:'8'}),
            input('return_count','回收实数',{type:'number',min:'0',max:'36',value:'7'})),
          el('div',{class:'fields'},Object.entries(fields).map(([name,label])=>input(name,label,
            {type:'number',min:'0',max:'1',step:'.01',value:'.2'}))),
        ],'交复点读数',async values=>{
          const numbers=Object.fromEntries(['table_count','return_count',...Object.keys(fields)].map(name=>[name,Number(values.get(name))]));
          await recount.reading(ticket.code,numbers);
          await load(ticket.code+' 读数已入账，旧建议失效。');
        }));
        return;
      }
      if(ticket.state==='signed') {
        panel.append(status('本单已完成，清点单 '+ticket.signed_frame+' 已签入。'));
        return;
      }
      panel.append(status('复点已入账，请到分段清点页按复点读数重算并签入。'));
    }
  }
  root.replaceChildren(titleBlock('曼禾 · 换人盲复点','缺件箱复点单','缺件箱按票差从小到大派单，同一宴台一次只派一张；复点员交读数前看不到原读数和建议。'),
    el('div',{class:'split'},board,panel));
  await load();
}

function currentUser() {
  try {
    const token=JSON.parse(sessionStorage.getItem('session'))?.token;
    if(!token) return null;
    const payload=JSON.parse(atob(token.split('.')[1].replace(/-/g,'+').replace(/_/g,'/')));
    return payload.sub;
  } catch { return null; }
}
