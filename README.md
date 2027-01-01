# printerface
[![Tests](https://github.com/shuckc/printerface/actions/workflows/tests.yml/badge.svg)](https://github.com/shuckc/printerface/actions/workflows/tests.yml) [![License](https://img.shields.io/badge/License-BSD%203--Clause-blue.svg)](https://opensource.org/licenses/BSD-3-Clause)

Printerface is an application that acts as a virtual printer, accepting LPD (Line Printer Daemon) documents and parses/renders them to PDF files. Documents are stored, searchable to users on your LAN using the build in web interface. Results can be browsed, emailed and automatically printed to modern network printers (anything with a CUPS/ppd driver). It has been used in production for over eight years by customers with legacy stock control/management systems, alarm pannels and fire pannels. Tea Engineering Ltd. provides commercial support and custom/integration services in the UK.

The service is written in Python, with a Javascript web front end using bootstrap JS. It has a rich JSON API and can be used as a centralised interface to legacy system output, whereby documents can be parsed and then consumed by downstream services. We have production instances with over 100k documents a year, 5-6M pages.

Computer systems as old as Windows NT4 can print to LPD printers as standard, so integration even into the most challenging environments is relatively easy compared to modifying legacy systems. Printerface provides a great path forward for customers trapped with old fixed-width, fanfold or pre-printed stationery systems, or struggling to maintain old dot-matrix line printers.

Often we can de-duplicate or drop entirely sections of the documents that are no longer required in hard copies, to reduce the environmental footprint of legacy print jobs.

## Quickstart

The following will checkout the source code, build a docker image and start an instance of printerface on localhost. The web interface listens on http://localhost:8081 ands the LPR printing endpoint will be running on tcp port 515. These steps roughly work on mac, linux and windows.

    $ git clone git@github.com:shuckc/printerface.git
    $ cd printerface
    $ docker build -t printerface:latest .
    $ docker create --name p1 -p 8081:8081 -p 515:1515 printerface
    $ docker start p1


## Source code & implementation notes

* `lpdserver.py` implements a UNIX LPD daemon for recieving print jobs, on asyncio
* `httpserver.py` the web server: path handlers and static files on aiohttp, handlers run on the event loop one at a time
* `mailer.py` asynchronous mail queue to Gmail. Each sent item keeps its recipients, subject, text and the mail server's answer (Gmail's `250 2.0.0 OK ... gsmtp`, from emails sent since this was added), and has its own page, `/sent/<id>`, linked from Sent Emails and the job page
* `docparser` recognise and parse some plain-text formats from 1990 to JSON. Quotations (`Quotatns`) are parsed like invoices, with their own field positions, and drawn on the invoice page worded as an estimate
* `stationery.py` format JSON to nice PDF files
* `printing.py` printing with CUPS via `lp`, queued and run in a worker thread. A document is listed as Pending from the moment it is queued (as are emails and uploads), and settles when `lp` (or the mail server, or the website) has answered. Each document sent is recorded (job, key, printer, CUPS request id or the error) in `~/printerface/printer.pickle`, newest first and trimmed to `[Printing] result_count` (the sent emails and uploads have their own `result_count` under `[Gmail]` and `[Web]`), and listed on the job page. The file is written from the main loop only when something changed
* `derived.py` a cache, `~/printerface/derived.pickle`, of what is slow to work out from a stored job: its parsed pages and the names of its PDFs. At startup a job whose file is unchanged and whose parser is unchanged takes these from the cache (a thousand jobs in under a second, against about eight), and a job that has left the loaded history drops out of the file the next time it is written (at most every three minutes, and at shutdown). The PDFs are not redrawn when the stationery changes: Settings > Stationery counts the documents drawn under older stationery and redraws them on request
* `printstatus.py` read-only CUPS status for the Printers page (one `lpstat -t` in the C locale, cached for 10s), and the check of whether auto-printing can work. lpstat can show a stuck or stopped queue but not that a page was printed

Job pickles that appear in `~/printerface/data/pickle` without arriving over LPD (copied in from another instance, say)
are picked up every few seconds, once they have been still for a couple of seconds, and are treated exactly like a job
that has just arrived: they go into the history in file name order and are auto-printed and auto-uploaded if their
type says so. So copy in only what should be acted on: a file older than everything in a full history is ignored, but
one inside it is not.

A GET never changes anything: sending an email, printing, editing the address book and saving or reverting a
template are POSTs, and their handlers return `httpserver.Redirect(...)` (a 303) to a page that is safe to refresh,
carrying at most a harmless note in the query string ("queued=1"). A POST that is refused re-renders the form
instead, with what was typed. New actions should follow the same pattern.

Requires **python 3.11** or later. The LPD receiver and the web server share one asyncio event loop (so the job list needs no locking); mail is queued on the loop and sent with smtplib in a worker thread.
Requirements are specified in requirements.txt
Unit tests run during `docker build` or with:

    $ python3.11 -m unittest discover --pattern=*.py

Uses python asyncio/aiohttp/smtplib, bootstrap web framework

Jobs, rendered PDFs, the email address book and `email.cfg` overrides live in `~/printerface`. Set the
`PRINTERFACE_HOME` environment variable to use a different directory, for example to run a second instance
against a copy of the data on other ports (`lpd_port` and `http_port` in `defaults.cfg`/`email.cfg`).

### Configuration

`defaults.cfg` lists every setting; `~/printerface/email.cfg` overrides what you need to, under the same section names:

* `[Stationery]` how documents are drawn: the company details, terms and logos on the PDFs. `quotation_terms` is the notice printed above the terms on a quotation. Settings > Stationery lists the values in use
* `[Printing]` what is done with documents once drawn: `auto_types` and `auto_printer` for printing on arrival, and `result_count` for the printed history
* `[Web]` the website documents are uploaded to (`base_url`, `api_key`), `auto_types` for uploading on arrival, and `result_count` for the upload history
* `[Main]` also has `brand`, the name at the left of the menu bar and in page titles (default `Printerface`), which is a way to tell instances apart
* `[Gmail]` the mail account and `result_count` for the sent history; `[Main]` ports, time zone and the like; `[History]` how many jobs to load and show

These were `[Printing]` (the company details) and `[Robot]` (auto-printing) before. A file written for those is still read, with a
notice in the log, and `tools/migrate_config.py` rewrites one in place (`--dry-run` shows the result first, and the original is kept).

### Email templates

The text offered when emailing a document comes from a template per document type: `invoice`, `purchase` and
`statement`, and `default` for every other kind of document (delivery notes, credit notes, reports...).
Templates are Mako files.
`~/printerface/templates/<type>.mako` is used if it exists, otherwise the copy shipped in `templates/` in the
source, so an install that never customises a template follows the repository. Edit them under
Settings > Email Templates, which previews the result against a real document (leave the filter blank for the
newest, or enter a document number or account).

The first line of the rendered template is the email's subject and the rest is the body (blank lines between
them don't count), so subjects can be generated from the document like the rest of the text, for example
`Invoice ${doc.ourref} from ${company.name}`. Both are filled into the compose form.

The default template has `${email.name}`, `${email.address}`, `${job.name}`, `${job.doctype}`, `${job.host}` and
`${company.name}`, `${company.email}`, `${company.website}`, but no document fields, since printerface doesn't read
the contents of those documents. Earlier releases kept one email
text in `email.pickle`; if there is one and no `default.mako` yet, it is saved as `~/printerface/templates/default.mako`
the first time this release starts (once only: reverting to the shipped default isn't undone by a restart).

In the email compose form, ticking or unticking a contact re-renders the suggested text for the chosen recipients
(`${email.name}` and `${email.address}` follow the ticks). Text you have already edited is kept, with a notice
offering to replace it. The form's script is `web/js/compose.js`; `test_compose.js` tests it with node and is skipped
where node isn't installed.

The other templates also have: `${doc.<field>}` (the document: `doc.ourref`, `doc.doc_num`, `doc.accno`, `doc.tot_due`,
`doc.customer`, ... - the editor lists them), `${email.name}`, `${email.address}`, `${job.name}`,
`${company.name}`. If an account has several documents in one print run `doc` is the last, and `all` describes them together:
`${all.numbers}` writes the document numbers as operations do in a subject (`336806/7`, from the first digit
that differs from the first number), `${all.list}` as words (`336806 and 336807`), `${all.total}` is the sum
(`all.tot_due`, `all.tot_net`, `all.tot_vat` likewise), and `${all.count}`, `${all.many}` (true for several)
and `${all.s}` (`s` for several) help with wording, for example `New Invoice${all.s} ${all.numbers}`. Use
`% for d in docs:` ... `% endfor` to visit each document. `% if doc.field:` / `% else:` / `% endif` and `##` comments work too.

The web interface has no authentication and Mako can run arbitrary python, so the editor only accepts that
subset (no calls, operators, `<% %>` blocks or names starting with an underscore; see `emailtemplates.validate`).
Files placed in `~/printerface/templates` by hand are trusted, but one that no longer renders falls back to the
shipped template with a warning.

`tools/compare_corpus.py` and `tools/replay_corpus.py` check a port or upgrade against real data: given a copy of
`data/pickle` and `data/pdf` from a running system, the first re-renders every job and compares the PDF text
with the PDFs the previous release produced, the second replays every stored payload through the LPD server.
`tools/compare_http.py` compares the read-only `/recent`, `/job` and `/raw` API of two running instances over the
jobs they both hold, for checking a candidate against the live release.

Jobs and the address book are stored as pickles. They are written with pickle protocol 2 (see
`PICKLE_PROTOCOL` in `textutil.py`) so that python 2.7 can still read them, and python 2 pickles from earlier
releases are converted when loaded. Print data is treated as latin-1 throughout, one byte per column.

### Detailed docker deploy

The Dockfile fully describes how to build a containerised printerface, including dependancies.

    $ git clone git@github.com:shuckc/printerface.git
    $ cd printerface
    $ docker build .

The built docker image does not appear on disk as a file, but is incorporated into docker's 'image repository'. To be able to use the docker image, you must tag it. For instance, build and tag like this:

    $ docker build -t printerface:latest .

If you wish to start a container locally, then you create a container, specifying the tagged image and provide the environment variables needed to start up successfully. You can do this as below:

    docker create --name p1 -p 8081:8081 -p 515:1515 printerface
    docker start p1

Note that the image is resolved permimently to a hash of some sort at this point. If you re-build and update the tag, you still need to throw away the container and recreate it.

     docker stop p1
     docker rm p1

On windows you may wish to mount the job storage directory externally, as follows:

    docker create --rm --name p1 -p 8081:8081 -p 515:1515 -v c:/Users/cshucks/printerface:/root/printerface printerface


### From-scratch userland python install

    $ mkdir ~/opt
    $ wget https://www.python.org/ftp/python/3.11.10/Python-3.11.10.tgz
    $ tar -xzf Python-3.11.10.tgz
    $ cd Python-3.11.10
    $ ./configure prefix=$HOME/opt --with-ensurepip=install
    $ make && make install
    $ ~/opt/bin/python3.11 -m pip install -r ~/repos/printerface/requirements.txt

On older distributions pip has no prebuilt wheels for `pillow`, so you also need a compiler and the
`libjpeg` and `zlib` development headers installed to build it.
