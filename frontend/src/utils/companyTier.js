/**
 * Company tier classifier for job filtering.
 * Tiers: MNC | Product | Unicorn | Mid-Market | Startup | Other
 */

const MNC_KEYWORDS = [
  'amazon','microsoft','google','meta','apple','ibm','oracle','sap','accenture',
  'infosys','tcs','wipro','hcl','cognizant','capgemini','deloitte','pwc','kpmg',
  'ey','ernst','mckinsey','bcg','bain','jp morgan','jpmorgan','goldman sachs',
  'morgan stanley','wells fargo','citibank','citi','hsbc','barclays','bnp',
  'adobe','salesforce','servicenow','workday','vmware','cisco','intel','qualcomm',
  'nvidia','amd','texas instruments','honeywell','siemens','abb','bosch',
  'samsung','lg electronics','sony','philips','ge ','general electric',
  '3m','johnson & johnson','jnj','pfizer','novartis','roche','astrazeneca',
  'unilever','p&g','procter','nestle','shell','bp ','exxon','chevron',
  'ford','gm ','general motors','toyota','bmw','volkswagen','mercedes',
  'mastercard','visa','american express','amex','paypal','stripe',
  'uber','airbnb','booking.com','expedia','netflix','twitter','linkedin',
  'atlassian','datadog','elastic','mongodb','snowflake','databricks',
  'thoughtworks','mphasis','l&t technology','ltts','l&t infotech','lti',
  'tech mahindra','zensar','hexaware','birlasoft','persistent','cyient',
  'concentrix','conduent','genpact','wns','firstsource','mflex',
  'societe generale','ubs','credit suisse','deutsche bank','nomura',
  'blackrock','fidelity','vanguard','state street',
  'amazon web services','aws','google cloud','gcp','azure','salesforce',
  'ntt data','fujitsu','hitachi','tata consultancy','tata digital',
  'globallogic','epam','luxoft','sapient','publicis',
];

const PRODUCT_KEYWORDS = [
  'flipkart','zomato','swiggy','ola','paytm','phonepe','cred','razorpay',
  'freshworks','zoho','druva','browserstack','postman','hasura','setu',
  'meesho','nykaa','bigbasket','lenskart','cars24','delhivery','shiprocket',
  'udaan','ofbusiness','infra.market','moglix','juspay','cashfree','groww',
  'zerodha','upstox','smallcase','cleartax','cleartax','taxbuddy',
  'miro','notion','linear','figma','canva','loom','airtable','webflow',
  'chargebee','leadsquared','kapture','exotel','ozonetel','knowlarity',
  'sprinklr','uniphore','sarvam','krutrim','sarvam ai','simplismart',
  'netapp','nutanix','purestorage','cohesity','rubrik',
  'postman','moengage','clevertap','webengage','netcore',
  'darwinbox','keka','greythr','bamboohr','workato',
  'cloudflare','fastly','akamai','zscaler','crowdstrike','sentinelone',
  'rubrik','veeam','commvault','cohesity',
  'hashicorp','terraform','pulumi','chef','puppet','ansible',
  'sumo logic','new relic','dynatrace','appdynamics',
];

const UNICORN_KEYWORDS = [
  'byju','byju\'s','unacademy','vedantu','physicswallah','pw ','physics wallah',
  'dream11','games24x7','mpl ','mobile premier','fancode',
  'policybazaar','acko','digit insurance','go digit',
  'oyo','treebo','fab hotels','zostel',
  'urban company','urbanclap','housejoy',
  'dunzo','blinkit','zepto','instamart',
  'rebel foods','freshmenu','box8',
  'boat lifestyle','noise ','fastrack','boat ',
  'ninjacart','dehaat','agristar','agribazaar',
  'stanza living','nestaway','nobroker',
  'mfine','practo','1mg','pharmeasy','healthkart','curefit',
  'khatabook','okCredit','vyapar','tally','busy accounting',
  'slice ','uni cards','one card','fi money','navi ','cred',
  'meesho','glowroad','shop101','bulbul',
  'eruditus','emeritus','upgrad','simplilearn','coursera india',
  'razorpay','payu','cashfree','instamojo','airpay',
  'ather energy','ola electric','revolt','simple energy','ultraviolette',
  'moglix','zetwerk','infra.market','ofbusiness','power2sme',
  'spinny','cars24','droom','carwale','cardekho',
  'licious','country delight','nandu\'s','freshtohome',
  'myntra','ajio','tata cliq','reliance retail',
  'milkbasket','jiomart','snapdeal',
];

const MID_MARKET_KEYWORDS = [
  'muthoot','shriram','bajaj finserv','mahindra finance','cholamandalam',
  'axis bank','hdfc bank','icici bank','kotak','indusind','yes bank','sbi',
  'adani','reliance','tata ','mahindra','godrej','birla','wipro','hdfc',
  'sun pharma','cipla','dr reddy','lupin','biocon','aurobindo','glenmark',
  'haier','voltas','blue star','carrier','daikin','mitsubishi electric',
  'havells','legrand','schneider','siemens india','abb india','ceat','mrf',
  'hero motocorp','bajaj auto','tvs ','royal enfield','suzuki','honda',
  'maruti','hyundai india','kia india','ford india','tata motors',
  'infobip','tanla','route mobile','valuefirst','kaleyra',
  'mpl ','gameskraft','nazara','octro','gameberry',
  'netsol','nucleus software','intellect design','i-flex','oracle financial',
  'mphasis','sonata software','kpit','tata elxsi','infoedge','naukri',
  'matrimony','99acres','jeevansathi','shaadi',
  'airtel','vodafone','jio','bsnl','mtnl','tata tele',
];

const STARTUP_KEYWORDS = [
  'labs','ventures','technologies','tech pvt','pvt ltd','inc ','llc',
  '.io','.ai','.co ','startup','early stage','series a','seed stage',
];

function normalise(name = '') {
  return name.toLowerCase().replace(/[^a-z0-9 ]/g, ' ').replace(/\s+/g, ' ').trim();
}

export function classifyCompany(name = '') {
  const n = normalise(name);

  if (MNC_KEYWORDS.some(k => n.includes(k))) return 'MNC';
  if (UNICORN_KEYWORDS.some(k => n.includes(k))) return 'Unicorn';
  if (PRODUCT_KEYWORDS.some(k => n.includes(k))) return 'Product Co.';
  if (MID_MARKET_KEYWORDS.some(k => n.includes(k))) return 'Mid-Market';
  if (STARTUP_KEYWORDS.some(k => n.includes(k))) return 'Startup';
  return 'Other';
}

export const TIER_ORDER = ['MNC', 'Unicorn', 'Product Co.', 'Mid-Market', 'Startup', 'Other'];

export const TIER_COLORS = {
  'MNC':         { bg: 'rgba(59,130,246,0.15)',  border: 'rgba(59,130,246,0.4)',  text: '#93c5fd' },
  'Unicorn':     { bg: 'rgba(139,92,246,0.15)',  border: 'rgba(139,92,246,0.4)',  text: '#c4b5fd' },
  'Product Co.': { bg: 'rgba(16,185,129,0.15)',  border: 'rgba(16,185,129,0.4)',  text: '#6ee7b7' },
  'Mid-Market':  { bg: 'rgba(245,158,11,0.15)',  border: 'rgba(245,158,11,0.4)',  text: '#fcd34d' },
  'Startup':     { bg: 'rgba(236,72,153,0.15)',  border: 'rgba(236,72,153,0.4)',  text: '#f9a8d4' },
  'Other':       { bg: 'rgba(100,116,139,0.12)', border: 'rgba(100,116,139,0.3)', text: '#94a3b8' },
};
