import { defineConfig, devices } from '@playwright/test';
export default defineConfig({ testDir:'./tests', reporter:[['html',{open:'never'}],['line']], use:{baseURL:'http://127.0.0.1:5173',trace:'on-first-retry'}, webServer:{command:'npm run dev -- --host 127.0.0.1',url:'http://127.0.0.1:5173',reuseExistingServer:true}, projects:[{name:'chromium',use:{...devices['Desktop Chrome']}}] });
