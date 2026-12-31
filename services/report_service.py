"""PDF Report Generator for EV Charge Tracker."""
import io
import logging
import os
import tempfile
from datetime import date, datetime

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from fpdf import FPDF

from models.database import db, Charge, AppConfig, ThgQuota, MaintenanceEntry
from services.stats_service import (
    get_summary_stats, get_monthly_stats, get_yearly_stats,
    get_ac_dc_stats, get_chart_data, get_vehicle_history,
)
from services.trips_service import get_trips, get_trip_summary
from services.maintenance_service import list_entries as list_maintenance, get_summary as get_maint_summary
from services.highlights_service import get_highlights
from services.i18n import format_date

logger = logging.getLogger(__name__)

# name of the car the PDF being built is about (set by generate_report)
_REPORT_CAR = None
from services import units as _U
from services.i18n import t as _t

# Colors
C_PRIMARY = '#2196F3'
C_SUCCESS = '#4CAF50'
C_WARNING = '#FF9800'
C_DANGER = '#F44336'
C_INFO = '#00BCD4'
C_DARK = '#333333'
C_LIGHT = '#F5F5F5'
C_PV = '#03A9F4'

plt.rcParams.update({
    'figure.facecolor': 'white',
    'axes.facecolor': 'white',
    'axes.grid': True,
    'grid.alpha': 0.3,
    'font.size': 9,
})


def _save_chart(fig, tmp_dir, name):
    path = os.path.join(tmp_dir, f'{name}.png')
    fig.savefig(path, dpi=150, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    return path


def _generate_charts(stats, monthly, chart_data, acdc, tmp_dir):
    """Generate all chart images and return dict of paths."""
    charts = {}
    labels = chart_data['monthly_labels']

    # 1. Monthly costs with average
    fig, ax = plt.subplots(figsize=(8, 3))
    costs = chart_data['monthly_cost']
    ax.bar(labels, costs, color=C_PRIMARY, alpha=0.8)
    if costs:
        avg = sum(costs) / len(costs)
        ax.axhline(avg, color=C_DANGER, linestyle='--', linewidth=1.5, label=f'Ø {avg:.2f} {_U.cur()}')
        ax.legend()
    ax.set_ylabel(_U.cur())
    ax.set_title(_t('dash.monthly_cost'), fontweight='bold')
    plt.xticks(rotation=45, ha='right')
    charts['monthly_cost'] = _save_chart(fig, tmp_dir, 'monthly_cost')

    # 2. Monthly kWh with average
    fig, ax = plt.subplots(figsize=(8, 3))
    kwh = chart_data['monthly_kwh']
    ax.bar(labels, kwh, color=C_SUCCESS, alpha=0.8)
    if kwh:
        avg = sum(kwh) / len(kwh)
        ax.axhline(avg, color=C_DANGER, linestyle='--', linewidth=1.5, label=f'Ø {avg:.1f} kWh')
        ax.legend()
    ax.set_ylabel('kWh')
    ax.set_title(_t('rpdf.monthly_kwh'), fontweight='bold')
    plt.xticks(rotation=45, ha='right')
    charts['monthly_kwh'] = _save_chart(fig, tmp_dir, 'monthly_kwh')

    # 3. Monthly CO2 with average
    fig, ax = plt.subplots(figsize=(8, 3))
    co2 = chart_data['monthly_co2']
    ax.bar(labels, co2, color=C_WARNING, alpha=0.8)
    if co2:
        avg = sum(co2) / len(co2)
        ax.axhline(avg, color=C_DANGER, linestyle='--', linewidth=1.5, label=f'Ø {avg:.2f} kg')
        ax.legend()
    ax.set_ylabel('kg CO₂')
    ax.set_title(_t('dash.monthly_co2'), fontweight='bold')
    plt.xticks(rotation=45, ha='right')
    charts['monthly_co2'] = _save_chart(fig, tmp_dir, 'monthly_co2')

    # 4. Cumulative cost
    fig, ax = plt.subplots(figsize=(8, 3))
    cum_labels = chart_data['cumulative_labels']
    ax.fill_between(range(len(cum_labels)), chart_data['cumulative_cost'], alpha=0.3, color=C_DANGER)
    ax.plot(range(len(cum_labels)), chart_data['cumulative_cost'], color=C_DANGER, linewidth=2)
    ax.set_xticks(range(0, len(cum_labels), max(1, len(cum_labels)//12)))
    ax.set_xticklabels([cum_labels[i] for i in range(0, len(cum_labels), max(1, len(cum_labels)//12))], rotation=45, ha='right')
    ax.set_ylabel(_U.cur())
    ax.set_title(_t('rpdf.cum_cost'), fontweight='bold')
    charts['cumulative_cost'] = _save_chart(fig, tmp_dir, 'cumulative_cost')

    # 5. Cumulative kWh
    fig, ax = plt.subplots(figsize=(8, 3))
    ax.fill_between(range(len(cum_labels)), chart_data['cumulative_kwh'], alpha=0.3, color=C_SUCCESS)
    ax.plot(range(len(cum_labels)), chart_data['cumulative_kwh'], color=C_SUCCESS, linewidth=2)
    ax.set_xticks(range(0, len(cum_labels), max(1, len(cum_labels)//12)))
    ax.set_xticklabels([cum_labels[i] for i in range(0, len(cum_labels), max(1, len(cum_labels)//12))], rotation=45, ha='right')
    ax.set_ylabel('kWh')
    ax.set_title(_t('rpdf.cum_kwh'), fontweight='bold')
    charts['cumulative_kwh'] = _save_chart(fig, tmp_dir, 'cumulative_kwh')

    # 6. CO2 Savings vs Verbrenner (Break-Even)
    fig, ax = plt.subplots(figsize=(8, 3.5))
    savings = chart_data['cumulative_co2_savings']
    battery_co2 = chart_data['battery_production_co2']
    ax.plot(range(len(cum_labels)), savings, color=C_SUCCESS, linewidth=2, label=_t('rpdf.co2_saving'))
    ax.axhline(battery_co2, color=C_DANGER, linestyle='--', linewidth=1.5, label=_t('rpdf.battery_prod', kg=f'{battery_co2:.0f}'))
    ax.fill_between(range(len(cum_labels)), savings, alpha=0.2, color=C_SUCCESS)
    ax.set_xticks(range(0, len(cum_labels), max(1, len(cum_labels)//12)))
    ax.set_xticklabels([cum_labels[i] for i in range(0, len(cum_labels), max(1, len(cum_labels)//12))], rotation=45, ha='right')
    ax.set_ylabel('kg CO₂')
    ax.set_title(_t('rpdf.co2_breakeven'), fontweight='bold')
    ax.legend()
    charts['co2_breakeven'] = _save_chart(fig, tmp_dir, 'co2_breakeven')

    # 7. AC/DC/PV Pie chart
    if acdc:
        fig, axes = plt.subplots(1, 3, figsize=(8, 3))
        colors_map = {'AC': C_SUCCESS, 'DC': C_WARNING, 'PV': C_PV}
        for i, (metric, title, unit) in enumerate([
            ('total_kwh', 'kWh', 'kWh'), ('total_cost', _t('rpdf.cost'), _U.cur()), ('count', _t('set.db_charges'), '')
        ]):
            vals = []
            lbls = []
            cols = []
            for ct in ['AC', 'DC', 'PV']:
                if ct in acdc:
                    vals.append(acdc[ct][metric])
                    lbls.append(f'{ct}: {acdc[ct][metric]}{" " + unit if unit else ""}')
                    cols.append(colors_map[ct])
            if vals:
                axes[i].pie(vals, labels=lbls, colors=cols, autopct='%1.0f%%', textprops={'fontsize': 7})
                axes[i].set_title(title, fontweight='bold', fontsize=9)
        plt.tight_layout()
        charts['acdc_pie'] = _save_chart(fig, tmp_dir, 'acdc_pie')

    # 8. Cost per kWh trend
    fig, ax = plt.subplots(figsize=(8, 2.5))
    cpk = chart_data['monthly_cost_per_kwh']
    ax.plot(labels, cpk, color=C_INFO, linewidth=2, marker='o', markersize=3)
    if cpk:
        avg = sum(cpk) / len(cpk)
        ax.axhline(avg, color=C_DANGER, linestyle='--', linewidth=1, label=f'Ø {avg:.2f} {_U.cur()}/kWh')
        ax.legend()
    ax.set_ylabel(_U.cur() + '/kWh')
    ax.set_title(_t('rpdf.price_trend_kwh'), fontweight='bold')
    plt.xticks(rotation=45, ha='right')
    charts['price_trend'] = _save_chart(fig, tmp_dir, 'price_trend')

    # 9. Monthly charge count
    fig, ax = plt.subplots(figsize=(8, 2.5))
    counts = chart_data['monthly_count']
    ax.bar(labels, counts, color=C_INFO, alpha=0.8)
    ax.set_ylabel(_t('dash.count'))
    ax.set_title(_t('rpdf.charges_per_month'), fontweight='bold')
    plt.xticks(rotation=45, ha='right')
    charts['monthly_count'] = _save_chart(fig, tmp_dir, 'monthly_count')

    # 10. Yearly comparison bar chart
    yearly = get_yearly_stats()
    if len(yearly) > 1:
        fig, ax = plt.subplots(figsize=(8, 3))
        years = [str(y['year']) for y in yearly]
        x = range(len(years))
        w = 0.25
        ax.bar([i - w for i in x], [y['kwh'] for y in yearly], w, label='kWh', color=C_SUCCESS)
        ax.bar(x, [y['cost'] for y in yearly], w, label=_t('rpdf.cost') + ' ' + _U.cur(), color=C_PRIMARY)
        ax.bar([i + w for i in x], [y['co2'] for y in yearly], w, label='CO₂ kg', color=C_WARNING)
        ax.set_xticks(x)
        ax.set_xticklabels(years)
        ax.set_title(_t('rpdf.yearly_cmp'), fontweight='bold')
        ax.legend()
        charts['yearly_comparison'] = _save_chart(fig, tmp_dir, 'yearly_comparison')

    return charts


def _generate_vehicle_history_charts(vh, tmp_dir):
    """Generate charts for vehicle history time series. Returns dict of paths."""
    if not vh or vh['summary']['count'] < 2:
        return {}

    series = vh['series']
    timestamps = [datetime.fromisoformat(t) for t in series['timestamps']]

    def _filtered(values):
        ts_out, val_out = [], []
        for t, v in zip(timestamps, values):
            if v is not None:
                ts_out.append(t)
                val_out.append(v)
        return ts_out, val_out

    def _line_chart(name, values, ylabel, title, color):
        ts_v, val_v = _filtered(values)
        if not val_v:
            return None
        fig, ax = plt.subplots(figsize=(8, 2.4))
        ax.plot(ts_v, val_v, color=color, linewidth=1.5)
        ax.fill_between(ts_v, val_v, alpha=0.15, color=color)
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontweight='bold')
        ax.xaxis.set_major_locator(mdates.AutoDateLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%d.%m.%y'))
        plt.xticks(rotation=45, ha='right', fontsize=7)
        return _save_chart(fig, tmp_dir, name)

    out = {}
    out['vh_soc']    = _line_chart('vh_soc',    series['soc'],             '%',           _t('rpdf.vh_soc'),        C_SUCCESS)
    _d = lambda vals: [_U.dist(v) for v in vals]
    _r = lambda vals: [_U.per_dist(v) for v in vals]
    out['vh_range']  = _line_chart('vh_range',  _d(series['range_km']),    _U.dist_label(), _t('dash.range'),       C_PRIMARY)
    out['vh_odo']    = _line_chart('vh_odo',    _d(series['odometer_km']), _U.dist_label(), _t('dash.odometer_label'), C_DARK)
    out['vh_12v']    = _line_chart('vh_12v',    series['battery_12v'],     '%',           _t('rpdf.v12'),           C_WARNING)
    out['vh_soh']    = _line_chart('vh_soh',    series['soh'],             '%',           'SoH (State of Health)',  C_DANGER)
    out['vh_regen']  = _line_chart('vh_regen',  series['regen_kwh'],       'kWh',         _t('rpdf.vh_regen'),      C_INFO)
    out['vh_cons']   = _line_chart('vh_cons',   _r(series['consumption_30d']), _U.cons_label(), _t('rpdf.vh_cons'), C_PV)
    return {k: v for k, v in out.items() if v}


def _maint_type_label(item_type):
    """Translated maintenance type; an unknown type keeps its raw text."""
    if not item_type:
        return ''
    key = 'maint.type_' + item_type
    label = _t(key)
    return item_type if not label or label == key else label


class EVReport(FPDF):
    @staticmethod
    def _clean(text):
        """Replace Unicode chars that latin-1 can't handle."""
        out = str(text).replace('—', '-').replace('–', '-').replace('·', '-').replace('²', '2').replace('₂', '2').replace('Ø', 'O').replace('€', _U.cur_code() + ' ')
        # v3.0.155: a currency sign the core font cannot draw (zł, ₹, ₩ …)
        # becomes its ISO code — fpdf would refuse the whole report otherwise
        try:
            out.encode('latin-1')
        except UnicodeEncodeError:
            out = out.replace(_U.cur(), _U.cur_code() + ' ')
        return out

    def header(self):
        self.set_font('Helvetica', 'B', 14)
        self.set_text_color(33, 33, 33)
        self.cell(0, 8, 'EV Charge Tracker - Report', align='C', new_x='LMARGIN', new_y='NEXT')
        self.set_font('Helvetica', '', 8)
        self.set_text_color(120, 120, 120)
        car = _REPORT_CAR or AppConfig.get('car_model', '') or 'EV'
        self.cell(0, 5, self._clean(_t('rpdf.created', car=car, date=format_date(date.today()))), align='C', new_x='LMARGIN', new_y='NEXT')
        self.ln(3)

    def footer(self):
        self.set_y(-15)
        self.set_font('Helvetica', 'I', 7)
        self.set_text_color(150, 150, 150)
        # '{nb}' is fpdf's page-count alias — passed through as itself
        self.cell(0, 10, self._clean(_t('rpdf.page', n=self.page_no(), nb='{nb}')), align='C')

    def section_title(self, title, need=0):
        # keep-with-next: a heading never sits alone at the foot of a page
        if need and self.get_y() + need > self.h - 20:
            self.add_page()
        self.set_font('Helvetica', 'B', 11)
        self.set_text_color(33, 150, 243)
        self.cell(0, 8, self._clean(title), new_x='LMARGIN', new_y='NEXT')
        self.set_draw_color(33, 150, 243)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(3)

    def kpi_table(self, rows_data):
        """Render KPI overview as a clean table.
        rows_data = list of lists of (label, value, unit) tuples.
        Each inner list becomes one row pair (header + value)."""
        total_w = self.w - self.l_margin - self.r_margin
        for items in rows_data:
            n = len(items)
            col_w = total_w / n
            # Label row
            self.set_font('Helvetica', '', 7)
            self.set_text_color(120, 120, 120)
            self.set_fill_color(245, 245, 245)
            for label, _, _ in items:
                self.cell(col_w, 5, self._clean(label), border='TLR', align='C', fill=True)
            self.ln()
            # Value row
            self.set_font('Helvetica', 'B', 9)
            self.set_text_color(33, 33, 33)
            for _, value, unit in items:
                txt = f'{value} {unit}'.strip()
                self.cell(col_w, 6, self._clean(txt), border='BLR', align='C')
            self.ln(8)

    def add_table(self, headers, rows, col_widths=None):
        if not col_widths:
            col_widths = [(self.w - self.l_margin - self.r_margin) / len(headers)] * len(headers)
        # Header
        self.set_font('Helvetica', 'B', 7)
        self.set_fill_color(33, 150, 243)
        self.set_text_color(255, 255, 255)
        for i, h in enumerate(headers):
            self.cell(col_widths[i], 6, self._clean(h), border=1, fill=True, align='C')
        self.ln()
        # Rows
        self.set_font('Helvetica', '', 7)
        self.set_text_color(33, 33, 33)
        for j, row in enumerate(rows):
            if j % 2 == 0:
                self.set_fill_color(245, 245, 245)
            else:
                self.set_fill_color(255, 255, 255)
            for i, cell in enumerate(row):
                self.cell(col_widths[i], 5, self._clean(str(cell)), border=1, fill=True, align='C')
            self.ln()

    def add_chart(self, path, w=180):
        if os.path.exists(path):
            if self.get_y() + 60 > self.h - 20:
                self.add_page()
            self.image(path, x=(self.w - w) / 2, w=w)
            self.ln(3)


def _fuel_page(pdf, vehicle_id, tmp_dir):
    """One page "comparison with the fuel car" (plan S6): the figures of the
    report page over everything logged, a chart and one sentence. Nothing is
    added when there is nothing to compare."""
    from services.i18n import get_language
    from services.report_range import build_report, resolve_range
    lang = get_language()
    start, end, _label = resolve_range('all', lang=lang, vehicle_id=vehicle_id)
    data = build_report(start, end, lang=lang, vehicle_id=vehicle_id, with_fuel_section=True)
    section, s = data.get('fuel_compare'), data['summary']
    if not section or not section['available']:
        return
    vol = _U.L_PER_GAL if _U.is_gal() else 1.0
    labels = section['labels']
    step = max(1, len(labels) // 14)
    fig, (top, low) = plt.subplots(2, 1, figsize=(8, 5.4), sharex=True)
    saved = [v or 0 for v in section['saved']]
    x = range(len(labels))
    top.bar(x, saved, color=[C_DANGER if v < 0 else C_SUCCESS for v in saved])
    top.axhline(0, color=C_DARK, linewidth=0.8)
    top.set_ylabel(_U.cur_code())
    top.set_title(_t('report.fcmp_saved_week' if section['by'] == 'week' else 'report.fcmp_saved_month'),
                  fontweight='bold')
    pts = [(i, v * vol) for i, v in enumerate(section['price']) if v is not None]
    low.plot([i for i, _ in pts], [v for _, v in pts], color=C_PRIMARY, marker='o', markersize=3)
    low.set_ylabel(f'{_U.cur_code()}/{_U.vol_label()}')
    title = _t('report.fcmp_price_title', grade=section['grade_label'])
    low.set_title(title[:1].upper() + title[1:], fontweight='bold')
    low.set_xticks(range(0, len(labels), step))
    low.set_xticklabels(labels[::step], rotation=45, ha='right')
    plt.tight_layout()
    path = _save_chart(fig, tmp_dir, 'fuel_compare')

    pdf.add_page()
    pdf.section_title(_t('report.fcmp_title'))
    pdf.add_chart(path)
    diff = s['cost_saved_eur']
    money = lambda v: _U.money_in(v, _U.cur_code())
    text = _t(
        'rpdf.fcmp_sentence',
        km=f"{_U.num(_U.dist(s['ratio_km']), 0)} {_U.dist_label()}",
        ice=money(s['ice_cost_eur']), ev=money(s['ratio_cost']),
        price=money(s['fuel_price_avg'] * vol), grade=s['fuel_grade_label'],
        l=_U.num(_U.per_dist(s['ice_l_per_100km']) / vol, 1),
        diff=_t('rpdf.fcmp_dearer' if diff < -0.005 else 'rpdf.fcmp_saved', x=money(abs(diff))))
    pdf.set_font('Helvetica', '', 9)
    pdf.set_text_color(33, 33, 33)
    pdf.multi_cell(0, 5, pdf._clean(text), new_x='LMARGIN', new_y='NEXT')
    if section['accuracy']['text']:
        pdf.ln(2)
        pdf.multi_cell(0, 5, pdf._clean(section['accuracy']['text']), new_x='LMARGIN', new_y='NEXT')
    if section['sources']:
        pdf.ln(2)
        pdf.set_font('Helvetica', 'I', 8)
        pdf.set_text_color(120, 120, 120)
        pdf.multi_cell(0, 4, pdf._clean(_t('report.fuel_sources',
                                            list=', '.join(x['title'] for x in section['sources']))),
                       new_x='LMARGIN', new_y='NEXT')


def generate_report(vehicle_id=None, car_name=None):
    """Generate a full PDF report. Returns bytes.

    v3.0.224: ``vehicle_id`` keeps every page to the car on screen (as the
    on-screen report does); None = all cars. ``car_name`` goes in the head.
    """
    global _REPORT_CAR
    _REPORT_CAR = car_name
    stats = get_summary_stats(vehicle_id=vehicle_id)
    if not stats:
        return None

    # v3.0.229: a car with a vendor energy report prints the SAME consumption,
    # recuperation and km-by-recuperation as the dashboard (one function:
    # services.energy_days.headline_for), not a charge-based second answer
    from services import energy_days as _ed
    try:
        hl = _ed.headline_for(vehicle_id) if isinstance(vehicle_id, int) else None
    except Exception:
        hl = None
    monthly = get_monthly_stats(vehicle_id=vehicle_id)
    yearly = get_yearly_stats(vehicle_id=vehicle_id)
    acdc = get_ac_dc_stats(vehicle_id=vehicle_id)
    chart_data = get_chart_data(vehicle_id=vehicle_id)
    vehicle_history = get_vehicle_history(vehicle_id=vehicle_id)

    tmp_dir = tempfile.mkdtemp()
    charts = _generate_charts(stats, monthly, chart_data, acdc, tmp_dir)
    vh_charts = _generate_vehicle_history_charts(vehicle_history, tmp_dir)

    pdf = EVReport()
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()

    # === Page 1: Overview KPIs ===
    pdf.section_title(_t('rpdf.overview'))

    kpi_rows = [
        [
            (_t('dash.total_cost'), f"{'~ ' if stats.get('estimated_cost') else ''}{_U.cur_code()} {stats['total_cost']:,.0f}", ''),
            (_t('dash.total_kwh'), f"{stats['total_kwh']:,.0f}", 'kWh'),
            (_t('set.db_charges'), str(stats['total_charges']), ''),
            ('CO2', f"{stats['total_co2_kg']:,.1f}", 'kg'),
        ],
        [
            (_t('report.kpi_avg_price'), f"{'~ ' if stats.get('estimated_cost') else ''}{_U.cur_code()} {stats['avg_eur_per_kwh']:.2f}", '/kWh'),
            (_t('rpdf.co2_saving'), f"{stats['co2_savings_pct']:.0f}", '%'),
            (_t('rpdf.thg_quota'), f"{_U.cur_code()} {stats['total_thg_eur']:,.0f}", ''),
            (_t('rpdf.net_cost'), f"{_U.cur_code()} {stats['net_cost']:,.0f}", ''),
        ],
    ]
    if stats.get('estimated_cost', 0) > 0:
        # prices nobody confirmed are part of the cost above
        kpi_rows.append([(_t('pest.of_which'),
                          f"~ {_U.cur_code()} {stats['estimated_cost']:,.2f}", '')])
    if stats.get('total_fees', 0) > 0:
        # v3.0.234: the cost above includes the providers' base fees.
        kpi_rows.append([
            (_t('fee.report_label'), f"{_U.cur_code()} {stats['total_fees']:,.2f}", ''),
            (_t('fee.report_charges'), f"{_U.cur_code()} {stats['charges_cost']:,.2f}", ''),
        ])
        # v3.0.306: one line "charging cost + base fee = total".
        kpi_rows.append([
            (_t('fee.sum_label'), _t('fee.sum_line').format(
                charges=f"{_U.cur_code()} {stats['charges_cost']:,.2f}",
                fees=f"{_U.cur_code()} {stats['total_fees']:,.2f}",
                sum=f"{_U.cur_code()} {stats['total_cost']:,.2f}"), ''),
        ])
    if stats.get('total_discount', 0) > 0:
        # v3.0.232: the figures above are net of discounts; say what came off.
        kpi_rows.append([
            (_t('disc.rpdf_saved'), f"{_U.cur_code()} {stats['total_discount']:,.2f}", ''),
            (_t('disc.dash_gross'), f"{_U.cur_code()} {stats['gross_cost']:,.2f}", ''),
        ])
    if stats.get('total_km', 0) > 0:
        kpi_rows.append([
            (_t('dash.odometer_label'), f"{_U.dist(stats['total_km']):,.0f}", _U.dist_label()),
            (_t('dash.consumption'),
             f"{_U.per_dist(hl['per100'] if hl else stats['consumption_with_recup']):.1f}", _U.cons_label()),
            (_t('rpdf.cost_per100'), f"{_U.cur_code()} {_U.per_dist(stats['cost_per_100km']):.2f}", ''),
            (_t('dash.recuperation'),
             f"{(hl['recovered'] if hl and hl['recovered'] is not None else stats['total_recuperation']):,.0f}", 'kWh'),
        ])
        kpi_rows.append([
            (_t('dash.charge_cycles'), str(stats['charge_cycles']), ''),
            (_t('rpdf.recup_cycles'), str(stats['recup_cycles']), ''),
            (_t('dash.km_by_recup'),
             f"{_U.dist(hl['recup_km'] if hl and hl['recup_km'] is not None else stats['recup_extra_km'], 0):,}", _U.dist_label()),
            (_t('rpdf.net_per100'), f"{_U.cur_code()} {_U.per_dist(stats['net_cost_per_100km']):.2f}", ''),
        ])
    drive = stats.get('drive') or {}
    if drive.get('known'):
        # what the energy used cost, next to what was paid for charging
        kpi_rows.append([
            (_t('rpdf.drive_cost'), f"{'~ ' if drive['estimated'] else ''}{_U.cur_code()} {drive['total_eur']:,.0f}", ''),
            (_t('report.kpi_used'), f"{drive['kwh']:,.0f}", 'kWh'),
            (_t('report.b_stock_after'), f"{_U.cur_code()} {drive['stock_end_eur']:,.2f}", ''),
        ])
    pdf.kpi_table(kpi_rows)

    first = stats.get('first_charge')
    last = stats.get('last_charge')
    if first and last:
        pdf.set_font('Helvetica', 'I', 8)
        pdf.set_text_color(120, 120, 120)
        pdf.cell(0, 5, pdf._clean(_t('rpdf.period', a=format_date(first), b=format_date(last))), align='C', new_x='LMARGIN', new_y='NEXT')
        pdf.ln(3)

    # === Charts ===
    pdf.section_title(_t('dash.monthly_cost'), need=100)
    pdf.add_chart(charts.get('monthly_cost', ''))

    pdf.section_title(_t('rpdf.monthly_kwh'), need=100)
    pdf.add_chart(charts.get('monthly_kwh', ''))

    pdf.section_title(_t('dash.monthly_co2'), need=100)
    pdf.add_chart(charts.get('monthly_co2', ''))

    pdf.add_page()
    pdf.section_title(_t('rpdf.cum_cost'), need=100)
    pdf.add_chart(charts.get('cumulative_cost', ''))

    pdf.section_title(_t('rpdf.cum_kwh'), need=100)
    pdf.add_chart(charts.get('cumulative_kwh', ''))

    pdf.section_title(_t('rpdf.co2_vs_ice'), need=100)
    pdf.add_chart(charts.get('co2_breakeven', ''))

    try:
        _fuel_page(pdf, vehicle_id, tmp_dir)
    except Exception:  # noqa: BLE001 - never lose the report over the comparison
        logger.exception('fuel comparison page failed')

    pdf.add_page()
    pdf.section_title(_t('rpdf.price_trend'), need=100)
    pdf.add_chart(charts.get('price_trend', ''))

    pdf.section_title(_t('rpdf.charges_per_month'), need=100)
    pdf.add_chart(charts.get('monthly_count', ''))

    if 'acdc_pie' in charts:
        pdf.section_title(_t('rpdf.acdc_cmp'), need=100)
        pdf.add_chart(charts.get('acdc_pie', ''))

    if 'yearly_comparison' in charts:
        pdf.section_title(_t('rpdf.yearly_cmp'), need=100)
        pdf.add_chart(charts.get('yearly_comparison', ''))

    # === Vehicle history (if data available) ===
    if vh_charts and vehicle_history:
        pdf.add_page()
        pdf.section_title(_t('rpdf.vehicle_history'))
        sm = vehicle_history['summary']
        last = sm['last']
        info_parts = [_t('rpdf.datapoints', n=sm['count'])]
        if sm.get('km_driven'):
            info_parts.append(_t('rpdf.driven', d=f"{_U.dist(sm['km_driven'], 0):,} {_U.dist_label()}"))
        if sm.get('soh_delta') is not None:
            info_parts.append(f"SoH Delta: {sm['soh_delta']:+.1f} %")
        if sm.get('regen_delta') is not None:
            info_parts.append(_t('rpdf.regen_cum', x=f"{sm['regen_delta']:+.0f}"))
        pdf.set_font('Helvetica', 'I', 8)
        pdf.set_text_color(120, 120, 120)
        pdf.cell(0, 5, pdf._clean(' - '.join(info_parts)), align='C', new_x='LMARGIN', new_y='NEXT')
        pdf.ln(2)

        for key in ('vh_soc', 'vh_range', 'vh_odo', 'vh_12v', 'vh_soh', 'vh_regen', 'vh_cons'):
            if key in vh_charts:
                pdf.add_chart(vh_charts[key], w=170)

        if last.get('lat') and last.get('lon'):
            pdf.set_font('Helvetica', '', 8)
            pdf.set_text_color(33, 33, 33)
            pdf.cell(0, 5, pdf._clean(_t('rpdf.last_location', pos=f"{last['lat']:.5f}, {last['lon']:.5f}")),
                     align='C', new_x='LMARGIN', new_y='NEXT')

    # === Recuperation by period (combined measured + km × rate fallback) ===
    regen_stats = stats.get('regen_stats')
    if regen_stats and not hl:      # the dashboard hides these buckets for a car with a report too
        pdf.add_page()
        pdf.section_title(_t('dash.regen_by_period'))
        pdf.set_font('Helvetica', 'I', 8)
        pdf.set_text_color(120, 120, 120)
        first_sync = regen_stats.get('first_sync')
        since_part = _t('rpdf.since', date=format_date(first_sync)) if first_sync else ''
        pdf.cell(0, 5, pdf._clean(
            _t('rpdf.regen_note', since=since_part,
               rate=f"{_U.per_dist(regen_stats['rate_kwh_per_km']):.3f} kWh/{_U.dist_label()}")
        ), align='C', new_x='LMARGIN', new_y='NEXT')
        pdf.ln(3)
        regen_kpi = [
            [
                (_t('dash.regen_today'), f"{regen_stats['today']:.1f}", 'kWh'),
                (_t('dash.regen_week'), f"{regen_stats['this_week']:.1f}", 'kWh'),
                (_t('dash.regen_month'), f"{regen_stats['this_month']:.1f}", 'kWh'),
                (_t('dash.regen_30d'), f"{regen_stats['last_30d']:.1f}", 'kWh'),
            ],
            [
                (_t('dash.vh_range_90d'), f"{regen_stats['last_90d']:.1f}", 'kWh'),
                (_t('dash.regen_year'), f"{regen_stats['this_year']:.1f}", 'kWh'),
                (_t('dash.regen_total'), f"{regen_stats['lifetime']:,.0f}", 'kWh'),
                (_t('rpdf.equiv'), f"{_U.dist(regen_stats['lifetime_km_equiv'], 0):,}", _U.dist_label()),
            ],
        ]
        pdf.kpi_table(regen_kpi)

    # === Highlights page ===
    highlights = get_highlights(vehicle_id=vehicle_id)
    if highlights:
        pdf.add_page()
        pdf.section_title(_t('dash.highlights'))
        pdf.set_font('Helvetica', '', 9)
        pdf.set_text_color(33, 33, 33)
        rows = []
        if 'cheapest_charge' in highlights:
            c = highlights['cheapest_charge']
            rows.append((_t('report.hl_cheapest_charge'), f"{_U.cur_code()} {c['eur_per_kwh']:.3f}/kWh ({c['kwh']:.1f} kWh, {c['type']}, {format_date(c['date'])})"))
        if 'most_expensive_charge' in highlights:
            c = highlights['most_expensive_charge']
            rows.append((_t('rpdf.hl_expensive'), f"{_U.cur_code()} {c['eur_per_kwh']:.3f}/kWh ({c['kwh']:.1f} kWh, {c['type']}, {format_date(c['date'])})"))
        if 'biggest_charge' in highlights:
            c = highlights['biggest_charge']
            rows.append((_t('report.hl_biggest_charge'), f"{c['kwh']:.1f} kWh ({c['type']}, {format_date(c['date'])})"))
        if 'longest_trip' in highlights:
            t = highlights['longest_trip']
            rows.append((_t('report.hl_longest_trip'), f"{_U.dist(t['km'], mi_nd=1)} {_U.dist_label()}"))
        if 'longest_park' in highlights:
            p = highlights['longest_park']
            rows.append((_t('rpdf.hl_longest_park'), _t('rpdf.days_label', days=p['days'], label=p['label'])))
        for label, value in rows:
            pdf.cell(60, 6, pdf._clean(label), border='B')
            pdf.cell(0, 6, pdf._clean(value), border='B', new_x='LMARGIN', new_y='NEXT')
        pdf.ln(3)

    # === Trips / Fahrtenbuch ===
    trips = get_trips(limit=200, vehicle_id=vehicle_id)
    if trips:
        trip_summary = get_trip_summary(vehicle_id=vehicle_id)
        pdf.add_page()
        pdf.section_title(_t('nav.trips'))
        pdf.set_font('Helvetica', 'I', 8)
        pdf.set_text_color(120, 120, 120)
        info_line = (
            _t('rpdf.trips_line', n=trip_summary['count'],
               total=f"{_U.dist(trip_summary['total_km']):,.0f} {_U.dist_label()}",
               hw=f"{_U.dist(trip_summary['home_work_km']):,.0f} {_U.dist_label()}")
        )
        if trip_summary.get('total_regen_kwh'):
            info_line += ' - ' + _t('rpdf.trips_regen', x=f"{trip_summary['total_regen_kwh']:,.1f}")
        pdf.cell(0, 5, pdf._clean(info_line), align='C', new_x='LMARGIN', new_y='NEXT')
        pdf.ln(2)

        headers = [_t('edit.date'), _t('trips.col_from'), _t('trips.col_to'), _U.dist_label(), 'SoC', _t('dash.recup_label')]
        cw = [22, 58, 58, 16, 16, 20]   # = 190 mm, the usable A4 width
        rows = []
        for tr in trips[:80]:
            d = format_date(tr['from'].get('departed_at') or '')
            from_ = (tr['from'].get('address') or tr['from'].get('name')
                     or tr['from'].get('label') or '-')[:36]
            to_ = (tr['to'].get('address') or tr['to'].get('name')
                   or tr['to'].get('label') or '-')[:36]
            from_ = '-' if from_ == 'unknown' else from_
            to_ = '-' if to_ == 'unknown' else to_
            soc = f"-{tr['soc_used']}%" if tr.get('soc_used') else '-'
            regen = f"+{tr['regen_kwh']:.1f}" if tr.get('regen_kwh') else '-'
            rows.append([d, from_, to_,
                         str(_U.dist(tr['km'], mi_nd=1)) if tr['km'] else '-', soc, regen])
        pdf.add_table(headers, rows, cw)

    # === Maintenance log ===
    maint = list_maintenance(vehicle_id=vehicle_id)   # v3.0.280: this car only
    if maint:
        m_summary = get_maint_summary(vehicle_id=vehicle_id)
        pdf.add_page()
        pdf.section_title(_t('maint.title'))
        pdf.set_font('Helvetica', 'I', 8)
        pdf.set_text_color(120, 120, 120)
        pdf.cell(0, 5, pdf._clean(_t('rpdf.maint_line', n=m_summary['count'], cost=f"{_U.cur_code()} {m_summary['total_cost']:.2f}")),
                 align='C', new_x='LMARGIN', new_y='NEXT')
        pdf.ln(2)
        headers = [_t('edit.date'), _t('hist.type'), _t('maint.field_title'), _U.dist_label(), _U.cur_code()]
        cw = [22, 34, 84, 25, 25]
        rows = []
        for e in maint:
            rows.append([
                format_date(e.date),
                _maint_type_label(e.item_type)[:18],
                (e.title or '')[:42],
                f"{_U.dist(e.odometer_km, 0):,}".replace(',', '.') if e.odometer_km else '-',
                f"{e.cost_eur:.2f}" if e.cost_eur else '-',
            ])
        pdf.add_table(headers, rows, cw)

    # === Tables ===
    pdf.add_page()
    pdf.section_title(_t('rpdf.acdc_stats'))
    if acdc:
        headers = [_t('hist.type'), _t('dash.count'), 'kWh', _t('rpdf.cost') + ' ' + _U.cur_code(), 'Ø ' + _U.cur_code() + '/kWh',
                   _t('rpdf.avg_kwh_charge'), _t('dash.avg_loss')]
        rows = []
        for ct in ['AC', 'DC', 'PV']:
            if ct in acdc:
                a = acdc[ct]
                rows.append([ct, str(a['count']), f"{a['total_kwh']:.1f}", f"{'~ ' if a['estimated'] else ''}{a['total_cost']:.2f}",
                             '-' if a['avg_eur_per_kwh'] is None else f"{'~ ' if a['estimated'] else ''}{a['avg_eur_per_kwh']:.2f}", f"{a['avg_kwh_per_charge']:.1f}", f"{a['avg_loss_pct']:.1f}"])
        pdf.add_table(headers, rows)
    pdf.ln(5)

    pdf.section_title(_t('rpdf.yearly_overview'))
    if yearly:
        headers = [_t('dash.year'), _t('dash.count'), 'kWh', _t('rpdf.cost') + ' ' + _U.cur_code(),
                   _t('dash.driven') + ' ' + _U.cur_code(), 'CO₂ kg',
                   _t('dash.thg') + ' ' + _U.cur_code(), _t('dash.net') + ' ' + _U.cur_code()]
        rows = [[str(y['year']), str(y['count']), f"{y['kwh']:.0f}",
                 f"{'~ ' if y['estimated'] else ''}{y['cost']:.0f}",
                 f"{y['drive']['total_eur']:.0f}" if y['drive']['known'] else '-',
                 f"{y['co2']:.0f}", f"{y['thg']:.0f}", f"{'~ ' if y['estimated'] else ''}{y['net_cost']:.0f}"] for y in yearly]
        pdf.add_table(headers, rows)
    pdf.ln(5)

    pdf.section_title(_t('rpdf.monthly_overview'))
    if monthly:
        headers = [_t('dash.regen_month'), _t('dash.count'), 'kWh', _t('rpdf.cost') + ' ' + _U.cur_code(),
                   _t('dash.driven'), 'CO₂ kg', 'Ø ' + _U.cur_code() + '/kWh',
                   _U.dist_label(), _t('report.lbl_loss') + ' %']
        rows = [[m['label'], str(m['count']), f"{m['kwh']:.0f}",
                 f"{'~ ' if m['estimated'] else ''}{m['cost']:.0f}",
                 f"{m['drive']['total_eur']:.0f}" if m['drive']['known'] else '-',
                 f"{m['co2']:.0f}", f"{m['cost_per_kwh']:.2f}", str(_U.dist(round(m['drive_km']) or m['km'], mi_nd=0)), f"{m['avg_loss_pct']:.1f}"]
                for m in monthly]
        cw = [20, 16, 18, 20, 30, 18, 22, 22, 22]
        pdf.add_table(headers, rows, cw)

    # Cleanup temp files
    for f in os.listdir(tmp_dir):
        try:
            os.remove(os.path.join(tmp_dir, f))
        except Exception:
            pass
    try:
        os.rmdir(tmp_dir)
    except Exception:
        pass

    return pdf.output()
