#!/usr/bin/env python3
"""Prove the calendar native contracts reject concrete broken implementations (private copies only)."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
MUTANTS = (
    ("first lookup ignores moved override bounds", "cal_rules.c", "for(unsigned i=0;i<s->noverrides;i++){\n        int64_t wall=cal_wall_seconds(s->overrides[i].event.start);", "for(unsigned i=0;0 && i<s->noverrides;i++){\n        int64_t wall=cal_wall_seconds(s->overrides[i].event.start);"),
    ("first lookup returns last in window", "cal_rules.c", "first->value=*o;first->found=true;return 1;", "first->value=*o;first->found=true;return 0;"),
    ("first lookup hides incomplete-query errors", "cal_rules.c", "if(cal_occurrences(s,lower,upper,offset,zone,first_candidate,&first)<0)return -1;", "if(cal_occurrences(s,lower,upper,offset,zone,first_candidate,&first)<0)return 0;"),
    ("first lookup never advances exhausted window", "cal_rules.c", "lower=upper;", "lower+=0;"),
    ("timed DTEND recurrence uses wall span", "cal_rules.c", "if(e->all_day){", "if(1 || e->all_day){"),
    ("unsafe imported event DURATION accepted", "cal_ics.c", "if(!nominal_date&&!exact_utc)return invalid(ENOTSUP);", "if(0 && !nominal_date&&!exact_utc)return invalid(ENOTSUP);"),
    ("floating absolute alarm accepted", "cal_ics.c", '||!utc||strcmp(e->zone,"UTC"))return invalid(ENOTSUP);', '||utc!=!strcmp(e->zone,"UTC"))return invalid(ENOTSUP);'),
    ("offset resource error becomes unknown zone", "cal_rules.c", "return bad(errno?errno:ENOENT);", "return bad(ENOENT);"),
    ("allocation failure quarantined as semantic", "cal_rules.c", "return error==ENOENT||", "return error==ENOMEM||error==ENOENT||"),
    ("store read resource errors swallowed", "cal_store.c", "if(!cal_series_error_local(error)&&error!=EACCES&&error!=EPERM&&error!=ELOOP&&error!=ENXIO)", "if(0 && !cal_series_error_local(error)&&error!=EACCES&&error!=EPERM&&error!=ELOOP&&error!=ENXIO)"),
    ("store directory scan errors swallowed", "cal_store.c", "if(!result && errno)result=-1;", "if(0 && !result && errno)result=-1;"),
    ("nominal reminders treated as elapsed", "cal_rules.c", "unsigned days=cal_reminder_nominal_days(event);", "unsigned days=0;"),
    ("next query bypasses shared reminder deadline", "cal_rules.c", "int result=cal_reminder_deadline(o,f->offset,f->zone,&at);", "int result=o->event->reminder_minutes<0?0:1;at=o->start-(int64_t)o->event->reminder_minutes*60;"),
    ("parser loses nominal duration component", "cal_ics.c", "if(nominal_days)*nominal_days=days;", "if(nominal_days)*nominal_days=days-days;"),
    ("export loses nominal duration days", "cal_ics.c", "unsigned days=cal_reminder_nominal_days(e);", "unsigned days=0;"),
    ("nominal elapsed rest coerced to more days", "cal_rules.c", "if(event->reminder_basis==CAL_REMINDER_NOMINAL)return event->reminder_days;", "if(event->reminder_basis==CAL_REMINDER_NOMINAL)return (unsigned)event->reminder_minutes/1440;"),
    ("reminder window drops offset margin", "cal_rules.h", "(40320LL * 60 + 172800)", "(40320LL * 60)"),
    ("editor leaves stale nominal day component", "cal_rules.c", "event->reminder_basis=CAL_REMINDER_AUTO;event->reminder_days=0;", "event->reminder_basis=CAL_REMINDER_AUTO;"),
    ("lookup matches template instead of recurrence identity", "cal_rules.c", "cal_when_compare(find->original,o->original)", "cal_when_compare(find->original,o->event->start)"),
    ("far moved override lost in lookup", "cal_rules.c", "for(unsigned i=0;i<s->noverrides;i++)if(!cal_when_compare(original,s->overrides[i].original))", "for(unsigned i=0;i<s->noverrides;i++)if(0 && !cal_when_compare(original,s->overrides[i].original))"),
    ("all-day UNTIL becomes DATE-TIME", "cal_ics.c", "date_write(r->until,e->all_day,r->until_utc,when)", "date_write(r->until,false,r->until_utc,when)"),
    ("UNTIL value type mismatch accepted", "cal_ics.c", "if(p->current.rule.until.year && p->until_date!=p->current.all_day)", "if(0 && p->current.rule.until.year && p->until_date!=p->current.all_day)"),
    ("write reopens replaced root", "cal_store.c", "flip_write_file(anchored,bytes,(size_t)size,0600)", "flip_write_file(path,bytes,(size_t)size,0600)"),
    ("count read error ignored", "cal_store.c", "if(scan_error){errno=scan_error;goto done;}", "if(0 && scan_error){errno=scan_error;goto done;}"),
    ("excluded occurrence reappears", "cal_rules.c", "if(!excluded(s,w) && occurrence_add(&list,e,w,w))", "if((!excluded(s,w)||1) && occurrence_add(&list,e,w,w))"),
    ("COUNT ignored", "cal_rules.c", "if(r->count && seen>=r->count)break;", "if(0 && r->count && seen>=r->count)break;"),
    ("missing monthly date clamped", "cal_rules.c", "if(!cal_when_valid(w))continue;", "if(!cal_when_valid(w))w.day=month_days(w.year,w.month);"),
    ("timezone offset lost", "cal_rules.c", "int64_t candidate=wall-off;", "int64_t candidate=wall;"),
    ("failed parse overwrites destination", "cal_ics.c", "if(!result)*out=*s;", "*out=*s;"),
    ("recurrence interval lost in export", "cal_ics.c", "if(r->interval>1){", "if(0 && r->interval>1){"),
    ("stale save accepted", "cal_store.c", "if(old->event.sequence!=(unsigned)expected)", "if(0 && old->event.sequence!=(unsigned)expected)"),
    ("event privacy widened", "cal_store.c", "flip_write_file(anchored,bytes,(size_t)size,0600)", "flip_write_file(anchored,bytes,(size_t)size,0644)"),
    ("uncertain publish called success", "cal_store.c", "if(result>=0){", "if(result>=0){result=0;"),
)

def main():
    control=subprocess.run([sys.executable,"-I",str(HERE/"test_calendar.py")],capture_output=True,text=True,timeout=40)
    if control.returncode:
        print(control.stdout+control.stderr,file=sys.stderr)
        raise SystemExit("baseline failed; no mutation claim is admissible")
    print("BASELINE PASS",flush=True)
    survived=[]
    with tempfile.TemporaryDirectory(prefix="calendar-mutants-") as directory:
        root=Path(directory)
        for index,(name,filename,old,new) in enumerate(MUTANTS):
            tree=root/str(index)/"tools/ux/calendar"
            shutil.copytree(HERE,tree,ignore=shutil.ignore_patterns("__pycache__"))
            atomic=tree.parents[1]/"platform/atomic-file"
            atomic.mkdir(parents=True)
            shutil.copy2(HERE.parents[1]/"platform/atomic-file/flip_write_file.h",atomic)
            path=tree/filename
            source=path.read_text()
            if source.count(old)!=1:
                raise SystemExit(f"mutation anchor changed: {name}: {source.count(old)}")
            path.write_text(source.replace(old,new,1))
            run=subprocess.run([sys.executable,"-I",str(tree/"test_calendar.py")],capture_output=True,text=True,timeout=40)
            # A build error is not a caught behavioural mutation. Ensure both native checks ran.
            if "error:" in run.stderr or "CalledProcessError" in run.stderr:
                print(run.stderr,file=sys.stderr)
                raise SystemExit(f"invalid mutant (build/setup failure): {name}")
            if run.returncode==0:
                survived.append(name)
                print("SURVIVED",name,flush=True)
            else:
                print("CAUGHT",name,flush=True)
    if survived:
        print("survived:",survived,file=sys.stderr)
        return 1
    print(f"{len(MUTANTS)}/{len(MUTANTS)} mutations caught")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
