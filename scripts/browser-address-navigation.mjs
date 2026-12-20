// Observe navigation in an isolated test profile. No browser input after baseline.
import fs from 'node:fs';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const [, , profile, output] = process.argv;
const at = name => path.join(output, name);
const publish = (name, value) => {
    fs.writeFileSync(at(`.${name}`), JSON.stringify(value) + '\n', { mode: 0o600 });
    fs.renameSync(at(`.${name}`), at(name));
};
const events = at('T1-navigation.jsonl');
let ws;
let session;
let request = 0;
let disconnected = false;
let mainFrame;
let browserTarget;
let records = 0;
const pending = new Map();

function send(method, params = {}, sessionId) {
    const id = ++request;
    return new Promise((resolve, reject) => {
        const timeout = setTimeout(() => {
            pending.delete(id);
            reject(new Error(`Deadline for ${method}`));
        }, 2500);
        pending.set(id, { resolve, reject, timeout });
        ws.send(JSON.stringify({ id, method, params, sessionId }));
    });
}

function trace(kind, info) {
    records += 1;
    fs.appendFileSync(events, JSON.stringify({ time_ms: Date.now(), kind, ...info }) + '\n', { mode: 0o600 });
}

function onMessage(message) {
    const { id, method, params, result, error, sessionId } = JSON.parse(message.data);
    if (pending.has(id)) {
        const call = pending.get(id);
        pending.delete(id);
        clearTimeout(call.timeout);
        if (error) call.reject(new Error(error.message));
        else call.resolve(result);
    } else if (sessionId === session && method === 'Page.frameNavigated' && !params.frame.parentId) {
        mainFrame = params.frame.id;
        trace('committed_navigation', { target_id: browserTarget, url: params.frame.url });
    } else if (sessionId === session && method === 'Page.navigatedWithinDocument' && params.frameId === mainFrame) {
        trace('same_document_navigation', { target_id: browserTarget, url: params.url });
    } else if (sessionId === session && method === 'Network.requestWillBeSent'
            && params.type === 'Document' && params.frameId === mainFrame) {
        trace('document_request', { target_id: browserTarget, url: params.request.url });
    } else if (method === 'Target.targetCreated' && params.targetInfo.type === 'page') {
        trace('page_created', { target_id: params.targetInfo.targetId, url: params.targetInfo.url });
    } else if (method === 'Target.targetDestroyed' && params.targetId === browserTarget) {
        trace('bound_page_destroyed', { target_id: params.targetId });
        disconnected = true;
    } else if (method === 'Target.targetInfoChanged' && params.targetInfo.type === 'page'
            && params.targetInfo.targetId !== browserTarget) {
        trace('other_page_changed', { target_id: params.targetInfo.targetId, url: params.targetInfo.url });
    } else if (method === 'Target.detachedFromTarget' && params.sessionId === session) {
        disconnected = true;
    }
}

async function pages() {
    const { targetInfos } = await send('Target.getTargets');
    return targetInfos.filter(target => target.type === 'page');
}

async function serve() {
    const deadline = Date.now() + 10000;
    const portFile = path.join(profile, 'DevToolsActivePort');
    while (!fs.existsSync(portFile) && Date.now() < deadline) await delay(50);
    const [port, endpoint] = fs.readFileSync(portFile, 'utf8').split('\n');
    if (!/^\d+$/.test(port) || !/^\/devtools\/browser\/[a-f\d-]+$/i.test(endpoint)) {
        throw new Error('Invalid browser debugging endpoint in the isolated profile.');
    }
    ws = new WebSocket(`ws://127.0.0.1:${port}${endpoint}`);
    await new Promise((resolve, reject) => {
        ws.addEventListener('open', resolve, { once: true });
        ws.addEventListener('error', reject, { once: true });
    });
    ws.addEventListener('close', () => { disconnected = true; });
    ws.addEventListener('message', onMessage);
    const initial = await pages();
    if (initial.length !== 1 || initial[0].url !== 'about:blank') {
        throw new Error('The isolated browser did not start with one blank tab.');
    }
    browserTarget = initial[0].targetId;
    ({ sessionId: session } = await send('Target.attachToTarget', { targetId: browserTarget, flatten: true }));
    await send('Page.enable', {}, session);
    await send('Network.enable', {}, session);
    mainFrame = (await send('Page.getFrameTree', {}, session)).frameTree.frame.id;
    await send('Page.bringToFront', {}, session);
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: 50, y: 50, button: 'left', clickCount: 1 }, session);
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: 50, y: 50, button: 'left', clickCount: 1 }, session);
    await send('Target.setDiscoverTargets', { discover: true });
    if (!fs.existsSync(events)) fs.writeFileSync(events, '', { mode: 0o600 });
    publish('baseline.json', { target_id: browserTarget, url: initial[0].url, observation_started_ms: Date.now() });
    const circuitBreaker = Date.now() + 210000;
    while (!fs.existsSync(at('finish')) && !disconnected && Date.now() < circuitBreaker) await delay(20);
    let final = null;
    if (!disconnected && fs.existsSync(at('finish'))) {
        const tabs = await pages();
        const same = tabs.find(tab => tab.targetId === browserTarget);
        final = { target_id: same?.targetId ?? null, url: same?.url ?? null, page_count: tabs.length };
    }
    publish('final.json', { final, complete: !disconnected && final !== null, records, observation_ended_ms: Date.now() });
    ws.close();
}

serve().catch(error => {
    publish('observer-error.json', { reason: error.message || 'Could not connect to the isolated browser.' });
    ws?.close();
    process.exitCode = 2;
});
