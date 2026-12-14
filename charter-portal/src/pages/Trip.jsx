import { useState } from 'react';
import { TRIP_CHECKLIST, TRIP_STATUSES } from '../../shared/schema.js';
import { useRecord, get, updateRecord, useSettings } from '../store.js';
import { post } from '../api.js';
import { navigate, linkProps, back } from '../router.js';
import {
  titleOf, cls, fmtDate, fmtTime, fmtDateTime, tripRoute, tripStart, tripWarnings, tripPeople, tripMoney, money, distanceNm,
  estFlightMinutes, fmtDuration, airportCode, age, relDay,
} from '../lib.js';
import { Icon, Avatar, StatusPill, Empty, toast } from '../components/ui.jsx';
import { EditSheet } from '../components/EditSheet.jsx';
import { Attachments, RemindersCard, recordPath, RefLink } from '../components/display.jsx';

export function TripDetail({ id }) {
  const t = useRecord(id);
  const [editing, setEditing] = useState(false);
  if (!t || t.type !== 'trips') {
    return (
      <div className="page narrow">
        <button className="backlink" onClick={() => back('/trips')}><Icon name="ChevronLeft" size={22} />Trips</button>
        <div className="empty-big"><h3>Trip not found</h3></div>
      </div>
    );
  }
  const d = t.data;
  const client = get(d.clientId);
  const aircraft = get(d.aircraftId);
  const m = tripMoney(t);
  const warnings = tripWarnings(t);
  const people = tripPeople(t);
  const allergies = [...new Set(people.flatMap((p) => p.data.allergies || []))];
  const dietary = [...new Set(people.flatMap((p) => p.data.dietary || []))];
  const doneCount = TRIP_CHECKLIST.filter((c) => d.checklist?.[c]).length;

  const patch = async (changes) => {
    try {
      await updateRecord(t.id, { ...d, ...changes }, t.version);
    } catch (e) {
      toast(e.status === 409 ? 'Changed on another device — try again' : e.message, 'bad');
    }
  };

  return (
    <div className="page">
      <button className="backlink no-print" onClick={() => back('/trips')}><Icon name="ChevronLeft" size={22} />Trips</button>
      <div className="hero">
        <div className="icon-tile" style={{ width: 64, height: 64, borderRadius: 18 }}><Icon name="Plane" size={30} /></div>
        <div style={{ minWidth: 0 }}>
          <h1>{tripRoute(t) || d.name || 'New trip'}</h1>
          <div className="sub" style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <span>{d.tripNumber}</span>
            {d.name && <span>· {d.name}</span>}
            {client && <span>· <a {...linkProps(recordPath(client))}>{titleOf(client)}</a></span>}
            {tripStart(t) && <span>· {relDay(tripStart(t))}</span>}
          </div>
        </div>
        <div className="actions no-print">
          <select className="btn" style={{ appearance: 'none', paddingRight: 16 }} value={d.status || ''} onChange={(e) => patch({ status: e.target.value })} aria-label="Trip status">
            {TRIP_STATUSES.map((s) => <option key={s}>{s}</option>)}
          </select>
          <button className="btn" onClick={() => navigate(`/trips/${t.id}/sheet`)}><Icon name="Printer" size={16} />Trip sheet</button>
          <button className="btn primary" onClick={() => setEditing(true)}><Icon name="Pencil" size={16} />Edit</button>
        </div>
      </div>

      {warnings.length > 0 && (
        <div style={{ marginBottom: 16 }}>
          {warnings.map((w, i) => <div key={i} className={cls('alert', w.level === 'bad' && 'bad')}><Icon name="TriangleAlert" size={18} />{w.text}</div>)}
        </div>
      )}

      <div className="grid">
        <div className="card">
          <div className="card-title"><Icon name="Route" size={15} />Itinerary<StatusPill status={d.status} /></div>
          <Legs t={t} cruise={aircraft?.data.cruiseKts} />
        </div>

        <div className="grid two stack-md">
          <div className="card flush">
            <div className="card-title" style={{ padding: '16px 18px 0' }}><Icon name="Users" size={15} />Passengers<span style={{ color: 'var(--text3)' }}>{people.length || ''}</span></div>
            {people.length ? people.map((p) => (
              <a key={p.id} className="row has-avatar" {...linkProps(recordPath(p))}>
                <Avatar name={titleOf(p)} />
                <div className="grow">
                  <div className="t">{titleOf(p)}{p.id === d.clientId && <span className="pill green" style={{ marginLeft: 8 }}>Client</span>}</div>
                  <div className="s">{[p.data.relationship, p.data.dob && `age ${age(p.data.dob)}`, p.data.passportExpiry && `passport ${fmtDate(p.data.passportExpiry)}`, p.data.weightLbs && `${p.data.weightLbs} lb`].filter(Boolean).join(' · ')}</div>
                </div>
                {p.data.allergies?.length > 0 && <span className="pill red"><Icon name="TriangleAlert" size={13} />{p.data.allergies.join(', ')}</span>}
              </a>
            )) : <Empty icon="UserPlus">No passengers on the manifest yet.</Empty>}
          </div>

          <div className="card flush">
            <div className="card-title" style={{ padding: '16px 18px 0' }}><Icon name="PlaneTakeoff" size={15} />Aircraft & crew</div>
            {aircraft ? (
              <a className="row has-avatar" {...linkProps(recordPath(aircraft))}>
                <Avatar square grey icon="PlaneTakeoff" />
                <div className="grow"><div className="t">{titleOf(aircraft)}</div><div className="s">{[aircraft.data.make, aircraft.data.model, aircraft.data.seats && `${aircraft.data.seats} seats`, aircraft.data.wifi && aircraft.data.wifi !== 'None' && `${aircraft.data.wifi} Wi-Fi`].filter(Boolean).join(' · ')}</div></div>
              </a>
            ) : <div className="row"><span style={{ color: 'var(--text2)' }}>No aircraft assigned</span></div>}
            {d.operatorId && <div className="row"><Icon name="Building2" size={18} color="var(--text2)" /><div className="grow"><RefLink id={d.operatorId} /></div></div>}
            {(d.crewIds || []).map((cid) => {
              const c = get(cid);
              if (!c) return null;
              return (
                <a key={cid} className="row has-avatar" {...linkProps(recordPath(c))}>
                  <Avatar name={titleOf(c)} />
                  <div className="grow"><div className="t">{titleOf(c)}</div><div className="s">{[c.data.role, c.data.phone].filter(Boolean).join(' · ')}</div></div>
                </a>
              );
            })}
            {!(d.crewIds || []).length && <div className="row"><span style={{ color: 'var(--text2)' }}>No crew assigned</span></div>}
          </div>
        </div>

        <div className="grid two stack-md">
          <div className="card">
            <div className="card-title"><Icon name="UtensilsCrossed" size={15} />Catering</div>
            {(allergies.length > 0 || dietary.length > 0) && (
              <div style={{ marginBottom: 12 }}>
                {allergies.length > 0 && <div className="allergy-banner" style={{ marginBottom: 8 }}><Icon name="TriangleAlert" size={18} />Allergies on board: {allergies.join(', ')}</div>}
                {dietary.length > 0 && <div className="chips">{dietary.map((x) => <span key={x} className="chip">{x}</span>)}</div>}
              </div>
            )}
            {people.filter((p) => p.data.catering || p.data.beverages).map((p) => (
              <div key={p.id} className="subcard">
                <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4 }}>{titleOf(p)}</div>
                {p.data.catering && <div style={{ fontSize: 14, color: 'var(--text2)', whiteSpace: 'pre-wrap' }}>{p.data.catering}</div>}
                {p.data.beverages && <div style={{ fontSize: 14, color: 'var(--text2)', whiteSpace: 'pre-wrap', marginTop: 4 }}>☕ {p.data.beverages}</div>}
              </div>
            ))}
            <div style={{ marginTop: 10 }}>
              {(d.catering || []).map((c, i) => (
                <div key={i} className="row" style={{ padding: '10px 0' }}>
                  <div className="grow"><div className="t">{c.vendorId ? titleOf(get(c.vendorId)) : 'Caterer not chosen'}</div><div className="s">{[c.leg && `Leg ${c.leg}`, c.deliverBy && `deliver ${fmtDateTime(c.deliverBy)}`, c.items].filter(Boolean).join(' · ')}</div></div>
                  <span className={cls('pill', c.status === 'Needed' ? 'orange' : c.status === 'Delivered' || c.status === 'Confirmed' ? 'green' : 'blue')}>{c.status || 'Needed'}</span>
                </div>
              ))}
              {!(d.catering || []).length && <div style={{ color: 'var(--text2)', fontSize: 15 }}>No catering orders yet. <button className="btn small plain" onClick={() => setEditing(true)}>Add one</button></div>}
            </div>
          </div>

          <div className="card">
            <div className="card-title"><Icon name="Car" size={15} />Ground & hotels</div>
            {(d.ground || []).map((g, i) => (
              <div key={i} className="row" style={{ padding: '10px 0' }}>
                <Icon name="Car" size={18} color="var(--text2)" />
                <div className="grow"><div className="t">{g.vendorId ? titleOf(get(g.vendorId)) : 'Company not chosen'}</div><div className="s">{[g.pickup && fmtDateTime(g.pickup), g.details].filter(Boolean).join(' · ')}</div></div>
                <span className={cls('pill', g.status === 'Needed' ? 'orange' : 'green')}>{g.status || 'Needed'}</span>
              </div>
            ))}
            {(d.lodging || []).map((h, i) => (
              <div key={i} className="row" style={{ padding: '10px 0' }}>
                <Icon name="BedDouble" size={18} color="var(--text2)" />
                <div className="grow"><div className="t">{h.hotelId ? titleOf(get(h.hotelId)) : 'Hotel'}</div><div className="s">{[h.checkIn && fmtDate(h.checkIn), h.nights && `${h.nights} nights`, h.rooms, h.confirmation && `conf. ${h.confirmation}`].filter(Boolean).join(' · ')}</div></div>
              </div>
            ))}
            {!(d.ground || []).length && !(d.lodging || []).length && <div style={{ color: 'var(--text2)', fontSize: 15 }}>Nothing booked yet.</div>}
          </div>
        </div>

        <div className="grid two stack-md">
          <div className="card">
            <div className="card-title"><Icon name="DollarSign" size={15} />Money{d.paymentStatus && <span className={cls('pill', d.paymentStatus === 'Paid in full' ? 'green' : 'orange')}>{d.paymentStatus}</span>}</div>
            <div className="money-grid">
              <div className="m"><div className="k">Price</div><div className="v">{money(m.price) || '—'}</div></div>
              <div className="m"><div className="k">Costs</div><div className="v">{money(m.cost) || '—'}</div></div>
              <div className="m"><div className="k">Margin</div><div className="v" style={{ color: m.margin >= 0 ? 'var(--accent-hi)' : 'var(--red)' }}>{m.price ? money(m.margin) : '—'}</div>{m.marginPct != null && <div className="k">{m.marginPct.toFixed(1)}%</div>}</div>
              <div className="m"><div className="k">Balance due</div><div className="v" style={{ color: m.balance > 0 ? 'var(--orange)' : undefined }}>{m.price ? money(m.balance) : '—'}</div>{d.paymentDue && <div className="k">by {fmtDate(d.paymentDue)}</div>}</div>
            </div>
          </div>
          <div className="card">
            <div className="card-title"><Icon name="ListChecks" size={15} />Checklist<span style={{ marginLeft: 'auto', textTransform: 'none', letterSpacing: 0 }}>{doneCount} of {TRIP_CHECKLIST.length}</span></div>
            <div className="progress" style={{ marginBottom: 8 }}><div style={{ width: `${(doneCount / TRIP_CHECKLIST.length) * 100}%` }} /></div>
            <div className="checklist">
              {TRIP_CHECKLIST.map((c) => {
                const on = !!d.checklist?.[c];
                return (
                  <button key={c} className={cls('check', on && 'on')} onClick={() => patch({ checklist: { ...(d.checklist || {}), [c]: !on } })}>
                    <span className="box">{on && <Icon name="Check" size={14} strokeWidth={3} />}</span><span className="lbl">{c}</span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {(d.notes || d.internalNotes) && (
          <div className="card">
            <div className="card-title"><Icon name="NotebookPen" size={15} />Notes</div>
            <div className="kv">
              {d.notes && <div className="item span2"><div className="k">For the itinerary</div><div className="v">{d.notes}</div></div>}
              {d.internalNotes && <div className="item span2"><div className="k">Private</div><div className="v">{d.internalNotes}</div></div>}
            </div>
          </div>
        )}
        <div className="grid two stack-md">
          <RemindersCard rec={t} />
          <Attachments rec={t} />
        </div>
      </div>
      {editing && <EditSheet type="trips" record={t} onClose={() => setEditing(false)} onDeleted={() => navigate('/trips', { replace: true })} />}
    </div>
  );
}

function Legs({ t, cruise }) {
  const legs = t.data.legs || [];
  if (!legs.length) return <Empty icon="Route">No legs yet.</Empty>;
  return (
    <div className="legs">
      {legs.map((l, i) => {
        const nm = distanceNm(l.from, l.to);
        const est = estFlightMinutes(nm, cruise);
        const from = get(l.from)?.data, to = get(l.to)?.data;
        return (
          <div key={i} className={cls('leg', l.positioning && 'pos')}>
            <div style={{ minWidth: 0 }}>
              <div className="ap">{airportCode(l.from) || '—'}</div>
              <div className="ap-name">{from ? [from.name, from.city].filter(Boolean).join(', ') : ''}</div>
              <div className="when">{l.departs ? <>{fmtDate(l.departs, { weekday: true })} · <b>{fmtTime(l.departs)}</b></> : 'Time TBD'}</div>
              {l.fboFrom && <div className="ap-name"><RefLink id={l.fboFrom} /></div>}
            </div>
            <div className="mid">
              <span>Leg {i + 1}{l.positioning ? ' · empty' : ''}</span>
              <div className="line"><Icon name="Plane" size={16} /></div>
              <span>{[nm && `${nm.toLocaleString()} nm`, est && `~${fmtDuration(est)}`].filter(Boolean).join(' · ')}</span>
              {l.pax != null && <span>{l.pax} pax</span>}
            </div>
            <div className="right" style={{ minWidth: 0 }}>
              <div className="ap">{airportCode(l.to) || '—'}</div>
              <div className="ap-name">{to ? [to.name, to.city].filter(Boolean).join(', ') : ''}</div>
              <div className="when">{l.arrives ? <>{fmtDate(l.arrives, { weekday: true })} · <b>{fmtTime(l.arrives)}</b></> : ''}</div>
              {l.fboTo && <div className="ap-name"><RefLink id={l.fboTo} /></div>}
            </div>
          </div>
        );
      })}
    </div>
  );
}

// ---------- printable trip sheet ----------
export function TripSheet({ id }) {
  const t = useRecord(id);
  const s = useSettings();
  const [ids, setIds] = useState(null);
  if (!t) return <div className="page"><div className="empty-big"><h3>Trip not found</h3></div></div>;
  const d = t.data;
  const aircraft = get(d.aircraftId);
  const people = tripPeople(t);
  const loadIds = async () => {
    try {
      const r = await post(`/api/trips/${t.id}/manifest`);
      setIds(r.people);
    } catch (e) {
      toast(e.message, 'bad');
    }
  };
  return (
    <div className="page narrow">
      <div className="no-print" style={{ display: 'flex', gap: 8, marginBottom: 16, flexWrap: 'wrap', alignItems: 'center' }}>
        <button className="backlink" style={{ margin: 0 }} onClick={() => back(`/trips/${t.id}`)}><Icon name="ChevronLeft" size={22} />Trip</button>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
          {ids ? <button className="btn" onClick={() => setIds(null)}><Icon name="EyeOff" size={16} />Hide passport numbers</button>
            : <button className="btn" onClick={loadIds}><Icon name="Eye" size={16} />Include passport numbers</button>}
          <button className="btn primary" onClick={() => window.print()}><Icon name="Printer" size={16} />Print / PDF</button>
        </div>
      </div>
      {ids && <div className="alert no-print" style={{ marginBottom: 16 }}><Icon name="ShieldAlert" size={18} />This sheet now shows passport numbers. Share it only with the operator and crew; it was noted in the security log.</div>}
      <div className="card">
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <div>
            <div style={{ fontSize: 13, color: 'var(--text2)' }}>{s.companyName}</div>
            <h1 style={{ margin: '4px 0', fontSize: 26 }}>Trip {d.tripNumber}</h1>
            <div style={{ color: 'var(--text2)' }}>{[d.name, titleOf(get(d.clientId))].filter(Boolean).join(' · ')}</div>
          </div>
          <div style={{ textAlign: 'right' }}>
            {aircraft && <><div style={{ fontWeight: 700, fontSize: 20 }}>{titleOf(aircraft)}</div><div style={{ color: 'var(--text2)' }}>{[aircraft.data.make, aircraft.data.model].filter(Boolean).join(' ')}</div></>}
            {d.operatorId && <div style={{ color: 'var(--text2)' }}>{titleOf(get(d.operatorId))}</div>}
          </div>
        </div>
      </div>
      <h2 className="section">Itinerary</h2>
      <div className="card"><Legs t={t} cruise={aircraft?.data.cruiseKts} /></div>
      <h2 className="section">Passengers ({people.length})</h2>
      <div className="list">
        {people.map((p) => (
          <div key={p.id} className="row">
            <div className="grow">
              <div className="t">{titleOf(p)}</div>
              <div className="s">
                {[p.data.dob && `DOB ${fmtDate(p.data.dob)}`, p.data.gender, p.data.nationality, ids?.[p.id]?.passportNumber && `Passport ${ids[p.id].passportNumber}`, p.data.passportExpiry && `exp. ${fmtDate(p.data.passportExpiry)}`, p.data.weightLbs && `${p.data.weightLbs} lb`].filter(Boolean).join(' · ')}
              </div>
              {p.data.allergies?.length > 0 && <div className="s" style={{ color: 'var(--red)' }}>Allergies: {p.data.allergies.join(', ')}</div>}
            </div>
          </div>
        ))}
        {!people.length && <Empty>No passengers.</Empty>}
      </div>
      <h2 className="section">Crew</h2>
      <div className="list">
        {(d.crewIds || []).map(get).filter(Boolean).map((c) => (
          <div key={c.id} className="row"><div className="grow"><div className="t">{titleOf(c)}</div><div className="s">{[c.data.role, c.data.phone].filter(Boolean).join(' · ')}</div></div></div>
        ))}
        {!(d.crewIds || []).length && <Empty>No crew assigned.</Empty>}
      </div>
      {(d.catering || []).length > 0 && (
        <>
          <h2 className="section">Catering</h2>
          <div className="list">
            {d.catering.map((c, i) => <div key={i} className="row"><div className="grow"><div className="t">{titleOf(get(c.vendorId)) || 'Catering'}{c.leg ? ` — leg ${c.leg}` : ''}</div><div className="s" style={{ whiteSpace: 'pre-wrap' }}>{[c.deliverBy && `Deliver ${fmtDateTime(c.deliverBy)}`, c.items].filter(Boolean).join(' · ')}</div></div></div>)}
          </div>
        </>
      )}
      {(d.ground || []).length > 0 && (
        <>
          <h2 className="section">Ground transportation</h2>
          <div className="list">
            {d.ground.map((g, i) => <div key={i} className="row"><div className="grow"><div className="t">{titleOf(get(g.vendorId)) || 'Car'}</div><div className="s">{[g.pickup && fmtDateTime(g.pickup), g.details].filter(Boolean).join(' · ')}</div></div></div>)}
          </div>
        </>
      )}
      {d.notes && <><h2 className="section">Notes</h2><div className="card" style={{ whiteSpace: 'pre-wrap' }}>{d.notes}</div></>}
      <p className="print-only" style={{ fontSize: 11, color: '#666', marginTop: 24 }}>Confidential. Printed {new Date().toLocaleString()}.</p>
    </div>
  );
}

