export type AIState = 'IDLE' | 'LISTENING' | 'THINKING' | 'EXECUTING' | 'SUCCESS' | 'ERROR';
export const stateMeta: Record<AIState, {label:string;color:string;sub:string}> = {
 IDLE:{label:'STANDBY',color:'#54d8ff',sub:'Awaiting command'}, LISTENING:{label:'LISTENING',color:'#88e4ff',sub:'Input channel open'}, THINKING:{label:'THINKING',color:'#a985ff',sub:'Synthesizing intent'}, EXECUTING:{label:'EXECUTING',color:'#ffbf69',sub:'Demo task in progress'}, SUCCESS:{label:'SUCCESS',color:'#6fffb0',sub:'Demo task complete'}, ERROR:{label:'ERROR',color:'#ff6d8c',sub:'Demo exception state'}
};
