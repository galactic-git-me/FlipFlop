"""Gateway resource ownership checks; fake upstream, no live service changes."""
import asyncio,sys,time,unittest
from pathlib import Path
from unittest.mock import AsyncMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server
import httpx
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from starlette.requests import ClientDisconnect

class GatewayCapacity(unittest.IsolatedAsyncioTestCase):
 async def test_closing_unstarted_response_releases_generation_slot(self):
  forwarder=server.PriorityForwarder();await forwarder.start()
  await forwarder._client.aclose()
  forwarder._client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,content=b'{"done":true}')))
  forwarder.gpu_request_body=AsyncMock(side_effect=lambda body:body)
  try:
   for _ in range(server.GENERATION_CONCURRENCY):
    _,_,body=await asyncio.wait_for(forwarder.submit(priority=1,method='POST',path='/api/chat',query='',body=b'{}',headers={}),timeout=1)
    await body.aclose()
   self.assertEqual(forwarder._generation_slots._value,server.GENERATION_CONCURRENCY,'Abandoned response bodies leaked all inference slots')
  finally:await forwarder.stop()
 async def test_stream_completion_and_double_close_release_exactly_once(self):
  class Bytes(httpx.AsyncByteStream):
   async def __aiter__(self):yield b'one';yield b'two'
  release=unittest.mock.Mock()
  upstream=httpx.Response(200,stream=Bytes())
  body=server.ManagedBody(upstream,release)
  self.assertEqual(b''.join([chunk async for chunk in body]),b'onetwo')
  await body.aclose();release.assert_called_once();self.assertTrue(upstream.is_closed)

 async def test_client_disconnect_before_body_iteration_closes_owner(self):
  release=unittest.mock.Mock()
  body=server.ManagedBody(httpx.Response(200,content=b'body'),release)
  response=server.ManagedStreamingResponse(body)
  with self.assertRaises(ClientDisconnect):
   await response({'type':'http','asgi':{'spec_version':'2.4'}},AsyncMock(),AsyncMock(side_effect=OSError('client disconnected')))
  self.assertTrue(body.closed);release.assert_called_once()

 async def test_expired_queued_call_is_pruned_before_admission(self):
  forwarder=server.PriorityForwarder()
  with patch.object(server,'QUEUE_WAIT_SECONDS',0.01):
   with self.assertRaises(server.HTTPException) as error:
    await forwarder.submit(priority=1,method='POST',path='/api/chat',query='',body=b'{}',headers={})
  self.assertEqual(error.exception.status_code,504)
  forwarder.prune_cancelled();self.assertEqual(forwarder._queue.qsize(),0)
  await asyncio.wait_for(forwarder._queue.join(),timeout=0.1)

 async def test_upstream_timeout_returns_capacity(self):
  forwarder=server.PriorityForwarder();await forwarder.start()
  await forwarder._client.aclose()
  def fail(request):raise httpx.ReadTimeout('upstream stalled')
  forwarder._client=httpx.AsyncClient(transport=httpx.MockTransport(fail))
  forwarder.gpu_request_body=AsyncMock(side_effect=lambda body:body)
  try:
   with self.assertRaises(server.HTTPException) as error:
    await forwarder.submit(priority=1,method='POST',path='/api/chat',query='',body=b'{}',headers={})
   self.assertEqual(error.exception.status_code,502)
   self.assertEqual(forwarder._generation_slots._value,server.GENERATION_CONCURRENCY)
  finally:await forwarder.stop()

 async def test_watchdog_deadline_cancels_stalled_upstream_and_releases_capacity(self):
  forwarder=server.PriorityForwarder();await forwarder.start()
  await forwarder._client.aclose()
  cancelled=[]
  async def stalled(request):
   try:await asyncio.sleep(1)
   except asyncio.CancelledError:
    cancelled.append(True)
    raise
  forwarder._client=httpx.AsyncClient(transport=httpx.MockTransport(stalled))
  forwarder.gpu_request_body=AsyncMock(side_effect=lambda body:body)
  try:
   with self.assertRaises(server.HTTPException) as error:
    await forwarder.submit(priority=1,method='POST',path='/api/chat',query='',body=b'{}',headers={},deadline_seconds=0.02)
   self.assertEqual(error.exception.status_code,504)
   await asyncio.wait_for(forwarder._queue.join(),1)
   self.assertEqual(cancelled,[True])
   self.assertEqual(forwarder._generation_slots._value,server.GENERATION_CONCURRENCY)
  finally:await forwarder.stop()

 async def test_client_timeout_cancels_non_deadline_upstream_and_releases_capacity(self):
  forwarder=server.PriorityForwarder();await forwarder.start()
  await forwarder._client.aclose()
  started=asyncio.Event();cancelled=[]
  async def stalled(request):
   started.set()
   try:await asyncio.Future()
   except asyncio.CancelledError:
    cancelled.append(True)
    raise
  forwarder._client=httpx.AsyncClient(transport=httpx.MockTransport(stalled))
  forwarder.gpu_request_body=AsyncMock(side_effect=lambda body:body)
  try:
   request=asyncio.create_task(forwarder.submit(priority=1,method='POST',path='/api/chat',query='',body=b'{}',headers={}))
   await asyncio.wait_for(started.wait(),0.5)
   request.cancel()
   with self.assertRaises(asyncio.CancelledError):await request
   await asyncio.wait_for(forwarder._queue.join(),0.5)
   self.assertEqual(cancelled,[True])
   self.assertEqual(forwarder._generation_slots._value,server.GENERATION_CONCURRENCY)
  finally:await forwarder.stop()

 async def test_stalled_close_cannot_hold_generation_slot(self):
  release=unittest.mock.Mock()
  response=httpx.Response(200,content=b'body')
  async def stalled_close():
   try:
    await asyncio.sleep(1)
   except asyncio.CancelledError:
    await asyncio.sleep(0.02)
  response.aclose=AsyncMock(side_effect=stalled_close)
  body=server.ManagedBody(response,release)
  with patch.object(server,'UPSTREAM_CLOSE_SECONDS',0.01):
   await asyncio.wait_for(body.aclose(),timeout=0.1)
  release.assert_called_once()
  await asyncio.sleep(0.03)

 async def test_full_queue_restart_requires_sustained_no_progress(self):
  forwarder=server.PriorityForwarder()
  loop=asyncio.get_running_loop()
  request=server.QueuedRequest(1,1,'POST','/api/chat','',b'{}',{},loop.create_future())
  with patch.object(server,'MAX_QUEUE',1),patch.object(server,'FULL_QUEUE_STALL_SECONDS',60):
   await forwarder._queue.put((1,1,request))
   self.assertFalse(forwarder.should_restart_stalled_queue(now=1000))
   forwarder._full_queue_since=900
   forwarder._last_progress_at=900
   self.assertTrue(forwarder.should_restart_stalled_queue(now=1000))
   forwarder.record_progress()
   self.assertFalse(forwarder.should_restart_stalled_queue(now=time.monotonic()))

 async def test_worker_pickup_without_output_does_not_count_as_progress(self):
  forwarder=server.PriorityForwarder();await forwarder.start()
  await forwarder._client.aclose()
  forwarder._client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,content=b'reply')))
  forwarder.gpu_request_body=AsyncMock(side_effect=lambda body:body)
  request=server.QueuedRequest(1,1,'POST','/api/chat','',b'{}',{},asyncio.get_running_loop().create_future())
  await forwarder._queue.put((1,1,request))
  last_progress=forwarder._last_progress_at
  worker=asyncio.create_task(forwarder._worker())
  try:
   _,_,body=await asyncio.wait_for(request.result,1)
   self.assertEqual(forwarder._last_progress_at,last_progress)
   await body.aclose()
   self.assertGreater(forwarder._last_progress_at,last_progress)
  finally:
   worker.cancel();await asyncio.gather(worker,return_exceptions=True)
   await forwarder.stop()

 async def test_not_full_queue_never_triggers_restart(self):
  forwarder=server.PriorityForwarder()
  with patch.object(server,'MAX_QUEUE',1):
   self.assertFalse(forwarder.should_restart_stalled_queue())
   self.assertIsNone(forwarder._full_queue_since)

 async def test_paused_admission_rejects_new_requests_until_resumed(self):
  forwarder=server.PriorityForwarder()
  await forwarder.pause_admission()
  with self.assertRaises(server.HTTPException) as error:
   await forwarder.submit(priority=1,method='POST',path='/api/chat',query='',body=b'{}',headers={})
  self.assertEqual(error.exception.status_code,503)
  self.assertEqual(forwarder._queue.qsize(),0)
  await forwarder.resume_admission()
  await forwarder.start()
  await forwarder._client.aclose()
  forwarder._client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,content=b'reply')))
  forwarder.gpu_request_body=AsyncMock(side_effect=lambda body:body)
  try:
   _,_,body=await asyncio.wait_for(forwarder.submit(priority=1,method='POST',path='/api/chat',query='',body=b'{}',headers={}),timeout=1)
   await body.aclose()
  finally:await forwarder.stop()

 async def test_maintenance_pause_endpoint_requires_token(self):
  app=server.create_app(1,'dev')
  async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
   with patch.object(server,'MAINTENANCE_TOKEN','test-secret'):
    denied=await client.post('/_maintenance/pause')
    self.assertEqual(denied.status_code,403)
    paused=await client.post('/_maintenance/pause',headers={'X-Ollama-Maintenance-Token':'test-secret'})
    self.assertEqual(paused.status_code,200)
    self.assertTrue(paused.json()['admission_paused'])
    self.assertTrue(server.forwarder.queue_state()['admission_paused'])
    resumed=await client.post('/_maintenance/resume',headers={'X-Ollama-Maintenance-Token':'test-secret'})
    self.assertEqual(resumed.status_code,200)
    self.assertFalse(resumed.json()['admission_paused'])

 async def test_non_json_upstream_endpoint_preserves_body_and_content_type(self):
  app=server.create_app(1,'dev')
  forwarder=server.forwarder
  previous_client=forwarder._client
  forwarder._client=httpx.AsyncClient(transport=httpx.MockTransport(
   lambda request:httpx.Response(200,content=b'ollama_up 1\\n',headers={'content-type':'text/plain; version=0.0.4'})
  ))
  try:
   async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
    response=await client.get('/metrics')
   self.assertEqual(response.status_code,200)
   self.assertEqual(response.text,'ollama_up 1\\n')
   self.assertEqual(response.headers['content-type'],'text/plain; version=0.0.4')
  finally:
   await forwarder._client.aclose()
   forwarder._client=previous_client

 async def test_watchdog_deadline_requires_maintenance_token_and_is_not_forwarded(self):
  release=unittest.mock.Mock()
  class Bytes(httpx.AsyncByteStream):
   async def __aiter__(self):yield b'{"message":{"content":"OK"}}'
  body=server.ManagedBody(httpx.Response(200,stream=Bytes()),release)
  app=server.create_app(1,'dev')
  async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
   with patch.object(server,'MAINTENANCE_TOKEN','test-secret'),patch.object(server.forwarder,'submit',new_callable=AsyncMock) as submit:
    submit.return_value=(200,{'content-type':'application/json'},body)
    denied=await client.post('/api/chat',json={'model':'qwen3:4b'},headers={'X-Ollama-Watchdog-Timeout-Seconds':'1'})
    self.assertEqual(denied.status_code,403)
    submit.assert_not_awaited()
    response=await client.post('/api/chat',json={'model':'qwen3:4b'},headers={
     'X-Ollama-Maintenance-Token':'test-secret','X-Ollama-Watchdog-Timeout-Seconds':'1'})
    self.assertEqual(response.status_code,200)
    self.assertEqual(submit.await_args.kwargs['deadline_seconds'],1.0)
    self.assertNotIn('x-ollama-maintenance-token',submit.await_args.kwargs['headers'])
    self.assertNotIn('x-ollama-watchdog-timeout-seconds',submit.await_args.kwargs['headers'])

 async def test_client_disconnect_cancels_waiting_generation_submission(self):
  app=server.create_app(1,'dev');started=asyncio.Event();cancelled=[]
  async def wait_for_generation(**kwargs):
   started.set()
   try:await asyncio.Future()
   except asyncio.CancelledError:
    cancelled.append(True)
    raise
  async def disconnected(request):return started.is_set()
  async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
   with patch.object(server.forwarder,'submit',side_effect=wait_for_generation),patch.object(server.Request,'is_disconnected',new=disconnected):
    response=await client.post('/api/chat',json={'model':'qwen3:4b'})
  self.assertEqual(response.status_code,499)
  self.assertEqual(cancelled,[True])

 async def test_client_disconnect_after_submission_completes_closes_stream(self):
  app=server.create_app(1,'dev');release=unittest.mock.Mock()
  body=server.ManagedBody(httpx.Response(200,content=b'reply'),release)
  async def disconnected(_request):
   await asyncio.sleep(0)
   return True
  async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
   with patch.object(server.forwarder,'submit',new_callable=AsyncMock,return_value=(200,{'content-type':'application/json'},body)),patch.object(server.Request,'is_disconnected',new=disconnected):
    response=await client.post('/api/chat',json={'model':'qwen3:4b'})
  self.assertEqual(response.status_code,499)
  self.assertTrue(body.closed)
  release.assert_called_once()

 async def test_handler_cancellation_after_submission_completes_closes_stream(self):
  app=server.create_app(1,'dev');release=unittest.mock.Mock();sleep_entered=asyncio.Event()
  body=server.ManagedBody(httpx.Response(200,content=b'reply'),release)
  original_sleep=asyncio.sleep
  async def connected(_request):
   await original_sleep(0)
   return False
  async def blocked_poll(_seconds):
   sleep_entered.set()
   await asyncio.Future()
  async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
   with patch.object(server.forwarder,'submit',new_callable=AsyncMock,return_value=(200,{'content-type':'application/json'},body)),patch.object(server.Request,'is_disconnected',new=connected),patch.object(server.asyncio,'sleep',new=blocked_poll):
    request=asyncio.create_task(client.post('/api/chat',json={'model':'qwen3:4b'}))
    await asyncio.wait_for(sleep_entered.wait(),1)
    request.cancel()
    with self.assertRaises(asyncio.CancelledError):await request
  self.assertTrue(body.closed)
  release.assert_called_once()

 async def test_supervisor_restarts_gateway_after_nonzero_exit(self):
  failed=unittest.mock.Mock(wait=unittest.mock.Mock(return_value=75))
  stopped=unittest.mock.Mock(wait=unittest.mock.Mock(return_value=0))
  with patch.object(server.subprocess,'Popen',side_effect=[failed,stopped]) as spawn,patch.object(server.time,'sleep') as sleep:
   server.supervise_gateway()
  self.assertEqual(spawn.call_count,2)
  sleep.assert_called_once_with(30)

if __name__=='__main__':unittest.main()
