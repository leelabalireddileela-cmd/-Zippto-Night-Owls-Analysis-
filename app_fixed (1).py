import json
from pathlib import Path
import pandas as pd
import streamlit as st
import plotly.express as px

st.set_page_config(page_title='Zippto Night Owl | Business Dashboard', page_icon='🌙', layout='wide')
DATA = Path(__file__).parent

@st.cache_data
def load_data():
    orders = pd.read_csv(DATA/'orders.csv')
    customers = pd.read_csv(DATA/'customers.csv')
    stores = pd.read_csv(DATA/'stores.csv')
    riders = pd.read_csv(DATA/'riders.csv')
    assignment = pd.read_csv(DATA/'experiment_assignment.csv')
    rider_cost = pd.read_csv(DATA/'cost_rider_by_hour.csv')
    costs = json.loads((DATA/'cost_sheet.json').read_text())

    raw_rows = len(orders)
    utc_rows = orders['created_at'].astype(str).str.endswith('Z').sum()
    duplicate_rows = int(orders.duplicated(subset=['order_id'], keep='first').sum())
    orders = orders.drop_duplicates(subset=['order_id'], keep='first').copy()
    # Convert timezone-aware timestamps to IST; keep naive timestamps as local time.
    def parse_created_at(value):
        stamp = pd.to_datetime(value, errors='coerce')
        if pd.isna(stamp):
            return pd.NaT
        if stamp.tzinfo is not None:
            return stamp.tz_convert('Asia/Kolkata').tz_localize(None)
        return stamp

    orders['created_at'] = orders['created_at'].map(parse_created_at)
    if orders['created_at'].isna().any():
        raise ValueError('Some orders have invalid or missing created_at timestamps.')

    def as_bool(series):
        if pd.api.types.is_bool_dtype(series):
            return series.fillna(False)
        return series.astype(str).str.strip().str.lower().isin(['true', '1', 'yes', 'y'])
    city_map = {
        'bombay':'Mumbai', 'mumbai':'Mumbai', 'bengaluru ':'Bengaluru',
        'bangalore':'Bengaluru', 'blr':'Bengaluru', 'gurgaon':'Gurugram',
        'gurugram':'Gurugram', 'hyderabad ':'Hyderabad', 'hyderabad':'Hyderabad', 'hyd':'Hyderabad'
    }
    original_city = orders['city'].astype(str).str.strip()
    orders['city'] = original_city.str.lower().map(city_map).fillna(original_city)
    stores['city'] = stores['city'].astype(str).str.strip()
    orders['hour'] = orders['created_at'].dt.hour
    orders['is_night'] = orders['hour'].between(0,3)
    launch = pd.Timestamp('2026-09-28 00:00:00')
    orders['since_launch'] = orders['created_at'] >= launch

    # Refund rows use the delivered order ID with a -R suffix.
    refunds = orders[orders.status.eq('REFUNDED')].copy()
    refunds['parent_order_id'] = refunds['order_id'].str.replace(r'-R$', '', regex=True)
    refund_by_order = refunds.groupby('parent_order_id')['gmv'].sum().abs()
    delivered = orders[(orders.status.astype(str).str.upper().eq('DELIVERED')) & (~as_bool(orders['is_test']))].copy()
    delivered['refund_gmv'] = delivered['order_id'].map(refund_by_order).fillna(0)
    delivered['net_gmv'] = delivered['gmv'] - delivered['refund_gmv']
    delivered['rider_cost'] = delivered['hour'].map(rider_cost.set_index('hour')['rider_cost_per_order']).fillna(0)
    delivered['net_revenue'] = costs['gross_margin_on_goods'] * (delivered['gmv'] - delivered['discount']) + delivered['delivery_fee']
    delivered['base_contribution'] = delivered['net_revenue'] - delivered['rider_cost'] - costs['packaging_cost_per_order']
    launch_orders = delivered[delivered.since_launch].copy()

    # Fixed night-store cost is charged for every enabled store-night after launch,
    # including store-nights with zero orders; allocate each store-night cost across its orders.
    enabled = stores[as_bool(stores['night_enabled'])].copy()
    last_launch_date = delivered.loc[delivered.since_launch, 'created_at'].max()
    if pd.isna(last_launch_date) or enabled.empty:
        store_nights = pd.DataFrame(columns=['store_id', 'date', 'n_orders', 'fixed_cost'])
    else:
        nights = pd.date_range(launch.normalize(), last_launch_date.normalize(), freq='D')
        store_nights = pd.MultiIndex.from_product(
            [enabled.store_id, nights], names=['store_id', 'date']
        ).to_frame(index=False)
    counts = launch_orders[launch_orders.is_night].assign(
        date=lambda x: x.created_at.dt.normalize()
    ).groupby(['store_id', 'date']).size().rename('n_orders')
    if not store_nights.empty:
        store_nights = store_nights.join(counts, on=['store_id', 'date']).fillna({'n_orders': 0})
        store_nights['fixed_cost'] = costs['night_store_cost_per_store_per_night_inr']
    else:
        store_nights['n_orders'] = pd.Series(dtype='float64')
        store_nights['fixed_cost'] = pd.Series(dtype='float64')
    # For store-nights with orders, allocated cost per order; zero-order nights remain in total fixed cost.
    alloc = store_nights[store_nights.n_orders.gt(0)].copy()
    alloc['cost_per_order'] = alloc.fixed_cost / alloc.n_orders
    alloc_map = alloc.set_index(['store_id','date'])['cost_per_order']
    launch_orders['date'] = launch_orders.created_at.dt.normalize()
    launch_orders['night_store_cost_allocated'] = 0.0
    night_mask = launch_orders.is_night
    keys = pd.MultiIndex.from_frame(launch_orders.loc[night_mask, ['store_id','date']])
    launch_orders.loc[night_mask, 'night_store_cost_allocated'] = alloc_map.reindex(keys).fillna(0).to_numpy()
    launch_orders['contribution'] = launch_orders.base_contribution - launch_orders.night_store_cost_allocated
    # Total city and overall margin also includes the fixed cost of zero-order store-nights.
    fixed_by_city = enabled.merge(store_nights.groupby('store_id').fixed_cost.sum().rename('fixed_cost'), on='store_id').groupby('city').fixed_cost.sum()
    fixed_total = float(store_nights.fixed_cost.sum())
    return locals()

D = load_data()
orders, launch_orders = D['orders'], D['launch_orders']
night = launch_orders[launch_orders.is_night]
day = launch_orders[~launch_orders.is_night]

st.title('🌙 Zippto Night Owl — Business Performance')
st.caption('India AI Open · Round 2 · Data Analyst (Gen AI) Build | All monetary values in INR')
with st.sidebar:
    st.header('Dashboard filters')
    cities = ['All cities'] + sorted(launch_orders.city.dropna().unique().tolist())
    city_choice = st.selectbox('City', cities)
    segment = st.radio('Order time', ['All', 'Night (00:00–03:59 IST)', 'Day'])
    st.caption('Night = orders placed from 00:00 to before 04:00 IST. Launch = 28 Sep 2026 onward.')

view = launch_orders.copy()
if city_choice != 'All cities': view = view[view.city.eq(city_choice)]
if segment.startswith('Night'): view = view[view.is_night]
elif segment == 'Day': view = view[~view.is_night]

# KPI row
k1,k2,k3,k4 = st.columns(4)
k1.metric('Delivered orders · all 16 weeks', f"{len(D['delivered']):,}")
k2.metric('Delivered orders · since launch', f"{len(launch_orders):,}")
k3.metric('Night order share · since launch', f"{len(night)/len(launch_orders)*100:.1f}%" if len(launch_orders) else '—')
k4.metric('Net GMV · since launch', f"₹{launch_orders.net_gmv.sum():,.0f}")

st.subheader('Order and service performance')
a,b,c = st.columns(3)
a.metric('Average night AOV', f"₹{night.gmv.mean():,.0f}" if len(night) else '—')
b.metric('Average day AOV', f"₹{day.gmv.mean():,.0f}" if len(day) else '—')
c.metric('Night on-time rate', f"{(night.delivered_minutes <= night.promised_minutes).mean()*100:.1f}%" if len(night) else '—')
a,b,c = st.columns(3)
a.metric('Day on-time rate', f"{(day.delivered_minutes <= day.promised_minutes).mean()*100:.1f}%" if len(day) else '—')
a.metric('Night refund rate', f"{night.refund_gmv.sum()/night.gmv.sum()*100:.2f}%" if night.gmv.sum() else '—')
c.metric('Day refund rate', f"{day.refund_gmv.sum()/day.gmv.sum()*100:.2f}%" if day.gmv.sum() else '—')

st.subheader('Net GMV by city since launch')
city_gmv = launch_orders.groupby('city', as_index=False).agg(GMV=('gmv','sum'), Refunds=('refund_gmv','sum'), Net_GMV=('net_gmv','sum')).sort_values('Net_GMV', ascending=False)
if not city_gmv.empty:
    st.plotly_chart(px.bar(city_gmv, x='city', y='Net_GMV', color='city', title='City ranking · Net GMV (₹)'), use_container_width=True)
else:
    st.info('No post-launch delivered orders are available for the city chart.')
st.dataframe(city_gmv, use_container_width=True, hide_index=True)

st.subheader('Contribution margin')
# Recompute aggregate CM using all fixed store-night costs, including zero-order store-nights.
night_base = night.base_contribution.sum()
night_rider_packaging_store = night_base - D['fixed_total']
day_cm = day.base_contribution.sum()
cm_table = pd.DataFrame([
 {'Period':'Night','Orders':len(night),'Total contribution (₹)':night_rider_packaging_store,'Contribution / order (₹)':night_rider_packaging_store/len(night) if len(night) else 0},
 {'Period':'Day','Orders':len(day),'Total contribution (₹)':day_cm,'Contribution / order (₹)':day_cm/len(day) if len(day) else 0}
])
st.dataframe(cm_table.style.format({'Total contribution (₹)':'₹{:,.0f}','Contribution / order (₹)':'₹{:,.2f}'}), use_container_width=True, hide_index=True)
city_night = night.groupby('city').agg(base=('base_contribution','sum'), orders=('order_id','count')).join(D['fixed_by_city']).fillna({'fixed_cost':0})
city_night['CM_per_night_order'] = (city_night.base-city_night.fixed_cost)/city_night.orders
if not city_night.empty:
    st.plotly_chart(px.bar(city_night.reset_index(), x='city', y='CM_per_night_order', title='Contribution margin per night order by city (₹)'), use_container_width=True)
else:
    st.info('No night-order city margin data is available yet.')

st.subheader('Night repeat behaviour')
night_customer_orders = night.groupby('customer_id').order_id.nunique()
repeat_rate = (night_customer_orders.ge(2).mean()*100) if len(night_customer_orders) else 0
st.metric('Night repeat rate', f'{repeat_rate:.1f}%', help='Customers with 2+ night orders divided by customers with at least 1 night order since launch.')

st.subheader('Free-delivery experiment')
exp = night.merge(D['assignment'][['customer_id','experiment_group']], on='customer_id', how='left')
exp_summary = exp.groupby('experiment_group').agg(night_orders=('order_id','nunique'), assigned_users=('customer_id','nunique')).reset_index()
assigned = D['assignment'].groupby('experiment_group').customer_id.nunique().rename('assigned_users')
exp_summary = exp_summary.drop(columns='assigned_users').merge(assigned, on='experiment_group', how='left')
exp_summary['night_orders_per_assigned_user'] = exp_summary.night_orders/exp_summary.assigned_users
st.dataframe(exp_summary, use_container_width=True, hide_index=True)
if set(exp_summary.experiment_group)=={'free_delivery','control'}:
    rates=exp_summary.set_index('experiment_group').night_orders_per_assigned_user
    lift=(rates['free_delivery']/rates['control']-1)*100 if rates['control'] else 0
    st.metric('Free-delivery lift vs control', f'{lift:.2f}%')

st.subheader('Data quality & selected records')
q1,q2,q3 = st.columns(3)
q1.metric('Duplicate order rows removed', f"{D['duplicate_rows']:,}")
q2.metric('Raw rows stamped UTC', f"{D['utc_rows']:,}")
q3.metric('Raw rows', f"{D['raw_rows']:,}")
st.caption('The detail table below follows the city and order-time filters in the sidebar.')
st.dataframe(view[['order_id','created_at','city','customer_id','store_id','gmv','discount','delivery_fee','refund_gmv','is_night','contribution']], use_container_width=True, hide_index=True)

st.download_button('Download filtered orders (CSV)', view.to_csv(index=False).encode('utf-8'), 'zippto_filtered_orders.csv', 'text/csv')
st.caption('Definitions and cost assumptions are taken from the supplied questions.md and cost_sheet.json. Review the report calculations before final submission.')
