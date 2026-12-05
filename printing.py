#!/usr/bin/env python3
import asyncio
import datetime
import os
import pickle
import re
import subprocess
import traceback
import unittest
import unittest.mock as mock

import mailer
import printstatus
from settings import config, HOME
from textutil import PICKLE_PROTOCOL

PRINT_TIMEOUT = 30
pickle_file = os.path.join(HOME, 'printer.pickle')


class PrintError(Exception):
	pass


class PrintLog(object):
	"""What was sent to CUPS, newest first, one record per document: the job and key it came from, the printer, and
	the CUPS request id (the name lpstat knows the job by) or the error. Kept in a side pickle, like the sent
	emails, so the job pickles are never rewritten. The newest `limit` records are kept ([Printing] result_count) and the file is only written, by flush(), when something changed."""

	def __init__(self, path=None, limit=None):
		self.path = path
		self.limit = limit if limit is not None else config.getint('Printing', 'result_count')
		self.records = []
		self.dirty = False
		if path:
			try:
				with open(path, 'rb') as f:
					self.records = pickle.load(f)
			except FileNotFoundError:
				pass
			except Exception:
				traceback.print_exc()
			del self.records[self.limit:]
			for r in self.records:
				if r.get('pending'):
					self.interrupted(r)

	def interrupted(self, record):
		"""A record still pending when the file was written belongs to a run that stopped before finishing it."""
		record['pending'] = False
		record['error'] = 'not finished: the server stopped before this completed'

	def add(self, record):
		self.records.insert(0, record)
		del self.records[self.limit:]
		self.dirty = True

	def for_job(self, job_name):
		"""The records made from this job, newest first."""
		return [r for r in self.records if r.get('job') == job_name]

	def flush(self):
		"""Write the history if it changed. Never raises: a full disk mustn't stop the server."""
		if not self.dirty or not self.path:
			return
		try:
			tmp = self.path + '.tmp'
			with open(tmp, 'wb') as f:
				pickle.dump(self.records, f, protocol=PICKLE_PROTOCOL)
			os.replace(tmp, self.path)
			self.dirty = False
		except Exception:
			traceback.print_exc()


printlog = PrintLog(pickle_file)


def getPrinters():
	"""Names of the CUPS queues, as the Printers page sees them (same lpstat call, so the two always agree).
	Empty if CUPS can't be asked, so the print menu is empty rather than offering a queue that doesn't exist."""
	try:
		return [p.name for p in printstatus.status().printers]
	except printstatus.LpstatError as e:
		print('[print] %s' % e)
		return []

def new_record(file, printer):
	ref = mailer.job_ref(file)
	return {'job': ref[0] if ref else None, 'key': ref[1] if ref else None, 'file': file, 'printer': printer,
		'request_id': None, 'added': datetime.datetime.now(), 'error': None, 'pending': False}

def run_lp(file, printer):
	"""Blocking: send a PDF to a CUPS queue with lp. Returns (request id, error), one of them None. lp reports the
	job's CUPS request id (KONICA_bizhub_192.168.12.10-12345), which is how the job shows up in lpstat."""
	cmd = ['lp', '-d', printer, file]
	request_id, error = None, None
	try:
		p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=PRINT_TIMEOUT,
			env=dict(os.environ, LC_ALL='C', LANG='C'), universal_newlines=True)
		m = re.search(r'request id is (\S+)', p.stdout)
		request_id = m.group(1) if m else None
		if p.returncode != 0:
			error = (p.stderr or p.stdout).strip() or 'lp failed (exit %d)' % p.returncode
	except FileNotFoundError:
		error = 'lp is not installed on this machine'
	except subprocess.TimeoutExpired:
		error = 'lp did not finish within %d seconds' % PRINT_TIMEOUT
	except OSError as e:
		error = 'lp could not be run: %s' % e
	print("[print] printer=%s file=%s request=%s error=%s" % (printer, file, request_id, error))
	return request_id, error

def printFile(file, printer):
	"""Send a PDF to a CUPS queue and wait, record the outcome in printlog and return the record. Raises PrintError,
	after recording it, if the job was not accepted. The web server uses PrintQueue instead, which doesn't wait."""
	record = new_record(file, printer)
	record['request_id'], record['error'] = run_lp(file, printer)
	printlog.add(record)
	if record['error']:
		raise PrintError(record['error'])
	return record


class PrintQueue(object):
	"""Sends queued documents to CUPS one at a time. A document is in the print history, marked pending, from the
	moment it is queued, and the record is filled in once lp has answered. lp can take seconds, so it runs in a
	worker thread (asyncio.to_thread); `append` is called from handlers and `start` / `close` from main.serve."""

	def __init__(self, queuesz=200):
		self.queue = asyncio.Queue(queuesz)
		self.task = None

	def start(self):
		self.task = asyncio.get_running_loop().create_task(self.run())

	async def close(self, timeout=60):
		if self.task:
			try:
				await asyncio.wait_for(self.queue.join(), timeout)
			except asyncio.TimeoutError:
				print('print: %d documents still queued at shutdown' % self.queue.qsize())
			self.task.cancel()
			self.task = None

	def append(self, file, printer):
		"""Queue one document and return its pending record. Raises asyncio.QueueFull if too many are waiting."""
		record = new_record(file, printer)
		record['pending'] = True
		self.queue.put_nowait(record)
		printlog.add(record)
		return record

	async def run(self):
		while True:
			record = await self.queue.get()
			try:
				record['request_id'], record['error'] = await asyncio.to_thread(run_lp, record['file'], record['printer'])
			except asyncio.CancelledError:
				raise
			except Exception as e:
				traceback.print_exc()
				record['error'] = repr(e)
			finally:
				record['pending'] = False
				printlog.dirty = True
				self.queue.task_done()


class TestPrintFile(unittest.TestCase):
	PDF = '/p/2026/ACC001/job-20261119-101010-ACC001.pdf'

	def setUp(self):
		self.log = PrintLog(None, limit=3)
		patch = mock.patch.object(__import__(__name__), 'printlog', self.log)
		patch.start()
		self.addCleanup(patch.stop)

	def lp(self, stdout='', stderr='', code=0):
		return mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], code, stdout, stderr))

	def test_records_the_request_id_against_job_and_key(self):
		with self.lp('request id is KONICA_bizhub_192.168.12.10-12345 (1 file(s))\n') as run:
			rec = printFile(self.PDF, 'KONICA_bizhub_192.168.12.10')
		self.assertEqual(['lp', '-d', 'KONICA_bizhub_192.168.12.10', self.PDF], run.call_args[0][0])
		self.assertEqual('KONICA_bizhub_192.168.12.10-12345', rec['request_id'])
		self.assertEqual(('job-20261119-101010', 'ACC001', None), (rec['job'], rec['key'], rec['error']))
		self.assertEqual([rec], self.log.for_job('job-20261119-101010'))
		self.assertEqual([], self.log.for_job('job-20000101-000000'))
		self.assertTrue(self.log.dirty)

	def test_a_refused_job_is_recorded_and_raised(self):
		with self.lp(stderr='lp: The printer or class does not exist.\n', code=1):
			with self.assertRaisesRegex(PrintError, 'does not exist'):
				printFile(self.PDF, 'default')
		self.assertEqual('lp: The printer or class does not exist.', self.log.records[0]['error'])
		self.assertIsNone(self.log.records[0]['request_id'])

	def test_no_lp_and_timeouts(self):
		with mock.patch('subprocess.run', side_effect=FileNotFoundError()):
			with self.assertRaisesRegex(PrintError, 'not installed'):
				printFile(self.PDF, 'x')
		with mock.patch('subprocess.run', side_effect=subprocess.TimeoutExpired('lp', 30)):
			with self.assertRaisesRegex(PrintError, 'did not finish'):
				printFile(self.PDF, 'x')
		self.assertEqual(2, len(self.log.records))

	def test_a_file_that_is_not_ours_has_no_job(self):
		with self.lp('request id is Q-1 (1 file(s))'):
			rec = printFile('/tmp/report.pdf', 'Q')
		self.assertEqual((None, None), (rec['job'], rec['key']))

	def test_a_queued_document_is_pending_until_lp_answers(self):
		async def go():
			q = PrintQueue()
			rec = q.append(self.PDF, 'Q')
			before = (rec['pending'], rec['request_id'], list(self.log.records))
			with self.lp('request id is Q-9 (1 file(s))'):
				q.start()
				await q.close()
			return rec, before
		rec, before = asyncio.run(go())
		self.assertEqual((True, None, [rec]), before)
		self.assertEqual((False, 'Q-9', None), (rec['pending'], rec['request_id'], rec['error']))
		self.assertTrue(self.log.dirty)

	def test_a_refused_queued_document_keeps_the_error_and_a_full_queue_is_not_recorded(self):
		async def go():
			q = PrintQueue(1)
			rec = q.append(self.PDF, 'Q')
			with self.assertRaises(asyncio.QueueFull):
				q.append(self.PDF, 'Q')
			with self.lp(stderr='lp: no such queue', code=1):
				q.start()
				await q.close()
			return rec
		rec = asyncio.run(go())
		self.assertEqual(1, len(self.log.records))
		self.assertEqual((False, 'lp: no such queue'), (rec['pending'], rec['error']))

	def test_a_record_pending_in_the_file_is_failed_on_load(self):
		import tempfile
		with tempfile.TemporaryDirectory() as d:
			path = os.path.join(d, 'p.pickle')
			log = PrintLog(path, limit=5)
			log.add(dict(new_record(self.PDF, 'Q'), pending=True))
			log.flush()
			again = PrintLog(path, limit=5)
		self.assertEqual(False, again.records[0]['pending'])
		self.assertIn('not finished', again.records[0]['error'])

	def test_keeps_only_the_newest(self):
		with self.lp('request id is Q-1 (1 file(s))'):
			for _ in range(5):
				printFile(self.PDF, 'Q')
		self.assertEqual(3, len(self.log.records))


class TestPrintLog(unittest.TestCase):
	def test_flush_only_when_dirty_and_survives_a_restart(self):
		import tempfile
		with tempfile.TemporaryDirectory() as d:
			path = os.path.join(d, 'printer.pickle')
			log = PrintLog(path, limit=2)
			log.flush()
			self.assertFalse(os.path.exists(path))           # nothing to write yet
			for n in range(3):
				log.add({'job': 'job-1', 'n': n})
			self.assertTrue(log.dirty)
			log.flush()
			self.assertFalse(log.dirty)
			self.assertEqual([2, 1], [r['n'] for r in PrintLog(path, limit=2).records])
			self.assertEqual([2], [r['n'] for r in PrintLog(path, limit=1).records])     # a smaller limit trims on load
			os.remove(path)
			log.flush()
			self.assertFalse(os.path.exists(path))           # clean: not rewritten

	def test_a_corrupt_file_starts_empty(self):
		import tempfile
		with tempfile.TemporaryDirectory() as d:
			path = os.path.join(d, 'printer.pickle')
			open(path, 'wb').write(b'garbage')
			with mock.patch('traceback.print_exc'):
				self.assertEqual([], PrintLog(path, limit=2).records)


if __name__=="__main__":
	print ('Installed printers: %s' % repr(getPrinters()))
