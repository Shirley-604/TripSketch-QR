// Own cancellation and idle timeout for each request, including page navigation.
export async function readStream<T extends {type: string; message?: string}>(url: string, payload: unknown,
  onEvent: (event: T) => void, signal?: AbortSignal) {
  const controller = new AbortController();
  let timedOut = false;
  const cancel = () => controller.abort();
  signal?.addEventListener('abort', cancel, {once:true});
  if (signal?.aborted) cancel();
  let timer: ReturnType<typeof setTimeout>;
  const reset = () => { clearTimeout(timer); timer = setTimeout(()=>{timedOut=true;controller.abort();}, 120000); };
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  try {
    reset();
    const response = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json',Accept:'text/event-stream'}, body:JSON.stringify(payload),signal:controller.signal});
    if (!response.ok) throw new Error(`请求失败: ${response.status}`);
    if (!response.body) throw new Error('浏览器不支持流式响应');
    reader = response.body.getReader();
    const decoder = new TextDecoder(); let buffer = '';
    const emit = (raw:string) => {
      const data = raw.split('\n').filter(line=>line.startsWith('data:')).map(line=>line.slice(5).trim()).join('\n');
      if (!data) return false;
      const event:T=JSON.parse(data);
      if (event.type==='error') throw new Error(event.message || '任务失败，请重试');
      onEvent(event);
      return event.type === 'result';
    };
    while (true) {
      const {value,done}=await reader.read();
      if (controller.signal.aborted) throw new DOMException('Aborted','AbortError');
      if (value?.length) reset();
      buffer += decoder.decode(value || new Uint8Array(),{stream:!done});
      buffer=buffer.replace(/\r\n/g,'\n');
      let boundary;
      while ((boundary=buffer.indexOf('\n\n'))!==-1) {
        if (emit(buffer.slice(0,boundary))) return;
        buffer=buffer.slice(boundary+2);
      }
      if (done) {if(buffer.trim())emit(buffer);break;}
    }
  } catch(error) {
    if (timedOut) throw new Error('连续两分钟未收到进度，已停止等待；原选择和行程已保留，可重试。');
    if (controller.signal.aborted) throw new Error('已取消，原选择和行程已保留。');
    throw error;
  } finally {clearTimeout(timer!);signal?.removeEventListener('abort',cancel);await reader?.cancel().catch(()=>{});reader?.releaseLock();}
}
