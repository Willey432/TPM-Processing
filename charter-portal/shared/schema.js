// Shared data model for the portal: every list, detail page and form is built from this file,
// and the server reads it to know which fields are encrypted and which dates expire.
//
// Field types: text, textarea, email, phone, url, date, datetime, number, money, select,
// multiselect, tags, boolean, ref (one linked record), refs (several), list (rows of sub-fields),
// checklist (named checkboxes), rating.
//
// sensitive: encrypted at rest, sent to devices only as "•••• 1234"; the full value is fetched
//            (and logged) when you tap Reveal.
// expiry:    the date shows up under "Expiring" on the Overview when it is near.

export const AIRCRAFT_CATEGORIES = [
  'Turboprop', 'Very Light Jet', 'Light Jet', 'Midsize Jet', 'Super Midsize Jet',
  'Heavy Jet', 'Ultra Long Range', 'VIP Airliner', 'Helicopter',
];

export const DIETARY = [
  'Vegetarian', 'Vegan', 'Pescatarian', 'Gluten-free', 'Dairy-free', 'Kosher', 'Halal',
  'Low-sodium', 'Keto', 'Paleo', 'Diabetic', 'No pork', 'No red meat',
];

export const COMMON_ALLERGIES = [
  'Peanuts', 'Tree nuts', 'Shellfish', 'Fish', 'Eggs', 'Milk', 'Soy', 'Wheat', 'Sesame',
  'Gluten', 'Latex', 'Penicillin', 'Pet dander', 'Bee stings',
];

export const CERT_NAMES = [
  'Type rating', 'Recurrent (simulator)', 'Part 135 checkride (135.293)', 'Line check (135.299)',
  'Instrument proficiency (135.297)', 'International procedures', 'CRM', 'RVSM', 'Upset recovery (UPRT)',
  'Flight attendant recurrent', 'CPR / AED', 'First aid', 'Food safety (ServSafe)',
  'Dangerous goods', 'Security (TSA)', 'Altitude physiology', 'Ditching / water survival',
  'Fire fighting', 'Passport', 'Visa', 'Global Entry',
];

export const TRIP_STATUSES = ['Inquiry', 'Quoted', 'Booked', 'Confirmed', 'In Progress', 'Completed', 'Cancelled'];

export const TRIP_CHECKLIST = [
  'Quote sent', 'Contract signed', 'Deposit received', 'Aircraft confirmed', 'Crew confirmed',
  'Passenger manifest sent', 'Catering ordered', 'Ground transport booked', 'FBO notified',
  'Itinerary sent to client', 'Paid in full', 'Post-trip follow-up',
];

const contactRows = {
  key: 'contacts', label: 'Contacts', type: 'list', span: 2,
  fields: [
    { key: 'name', label: 'Name', type: 'text' },
    { key: 'role', label: 'Role', type: 'text' },
    { key: 'phone', label: 'Phone', type: 'phone' },
    { key: 'email', label: 'Email', type: 'email' },
  ],
};

const ratingField = { key: 'rating', label: 'Your rating', type: 'rating' };

const passportFields = [
  { key: 'dob', label: 'Date of birth', type: 'date' },
  { key: 'gender', label: 'Gender (as on passport)', type: 'select', options: ['Female', 'Male', 'X'] },
  { key: 'nationality', label: 'Nationality', type: 'text', placeholder: 'e.g. United States' },
  { key: 'passportNumber', label: 'Passport number', type: 'text', sensitive: true },
  { key: 'passportCountry', label: 'Passport issuing country', type: 'text' },
  { key: 'passportExpiry', label: 'Passport expiry', type: 'date', expiry: true },
  { key: 'knownTraveler', label: 'Known Traveler / Global Entry #', type: 'text', sensitive: true },
  { key: 'redress', label: 'Redress #', type: 'text', sensitive: true },
  { key: 'weightLbs', label: 'Weight (lbs, for weight & balance)', type: 'number' },
];

const preferenceFields = [
  { key: 'allergies', label: 'Allergies', type: 'tags', suggestions: COMMON_ALLERGIES, alert: true, span: 2 },
  { key: 'dietary', label: 'Dietary', type: 'multiselect', options: DIETARY, span: 2 },
  { key: 'catering', label: 'Preferred catering', type: 'textarea', span: 2, placeholder: 'Favourite dishes, restaurants to order from, snacks…' },
  { key: 'beverages', label: 'Beverages', type: 'textarea', span: 2, placeholder: 'Coffee order, wine, water brand…' },
  { key: 'cabin', label: 'Cabin & comfort', type: 'textarea', span: 2, placeholder: 'Temperature, seat, newspapers, blankets…' },
  { key: 'pets', label: 'Pets', type: 'text', span: 2 },
];

export const ENTITIES = {
  trips: {
    label: 'Trips', singular: 'Trip', icon: 'Plane', group: 'Operations',
    title: (r) => r.name || r.tripNumber || 'Trip',
    searchKeys: ['tripNumber', 'name', 'notes'],
    sort: (a, b) => (firstLegDate(b) || '').localeCompare(firstLegDate(a) || ''),
    sections: [
      {
        title: 'Trip', fields: [
          { key: 'tripNumber', label: 'Trip number', type: 'text', placeholder: 'Assigned automatically' },
          { key: 'name', label: 'Trip name', type: 'text', placeholder: 'e.g. Aspen ski weekend' },
          { key: 'clientId', label: 'Client', type: 'ref', ref: ['clients'], required: true },
          { key: 'status', label: 'Status', type: 'select', options: TRIP_STATUSES, default: 'Inquiry' },
          { key: 'tripType', label: 'Type', type: 'select', options: ['One way', 'Round trip', 'Multi-leg', 'Empty leg'] },
          { key: 'international', label: 'International', type: 'boolean' },
        ],
      },
      {
        title: 'Itinerary', fields: [
          {
            key: 'legs', label: 'Legs', type: 'list', span: 2, addLabel: 'Add leg',
            fields: [
              { key: 'from', label: 'From', type: 'ref', ref: ['airports'], airport: true },
              { key: 'to', label: 'To', type: 'ref', ref: ['airports'], airport: true },
              { key: 'departs', label: 'Departs (local)', type: 'datetime' },
              { key: 'arrives', label: 'Arrives (local)', type: 'datetime' },
              { key: 'fboFrom', label: 'Departure FBO', type: 'ref', ref: ['fbos'] },
              { key: 'fboTo', label: 'Arrival FBO', type: 'ref', ref: ['fbos'] },
              { key: 'pax', label: 'Passengers', type: 'number' },
              { key: 'positioning', label: 'Positioning / empty leg', type: 'boolean' },
              { key: 'notes', label: 'Leg notes', type: 'text' },
            ],
          },
        ],
      },
      {
        title: 'Aircraft & crew', fields: [
          { key: 'aircraftId', label: 'Aircraft', type: 'ref', ref: ['aircraft'] },
          { key: 'operatorId', label: 'Operator', type: 'ref', ref: ['operators'] },
          { key: 'crewIds', label: 'Crew', type: 'refs', ref: ['crew'], span: 2 },
        ],
      },
      {
        title: 'Passengers', fields: [
          { key: 'passengerIds', label: 'Passengers', type: 'refs', ref: ['clients', 'passengers'], span: 2 },
        ],
      },
      {
        title: 'Catering', fields: [
          {
            key: 'catering', label: 'Catering orders', type: 'list', span: 2, addLabel: 'Add catering order',
            fields: [
              { key: 'vendorId', label: 'Caterer', type: 'ref', ref: ['caterers'] },
              { key: 'leg', label: 'For leg', type: 'text', placeholder: 'e.g. 1 or KTEB → KPBI' },
              { key: 'deliverBy', label: 'Deliver by (local)', type: 'datetime' },
              { key: 'status', label: 'Status', type: 'select', options: ['Needed', 'Ordered', 'Confirmed', 'Delivered'] },
              { key: 'items', label: 'Order', type: 'textarea' },
              { key: 'cost', label: 'Cost', type: 'money' },
            ],
          },
        ],
      },
      {
        title: 'Ground & lodging', fields: [
          {
            key: 'ground', label: 'Ground transportation', type: 'list', span: 2, addLabel: 'Add ground transport',
            fields: [
              { key: 'vendorId', label: 'Company', type: 'ref', ref: ['transport'] },
              { key: 'pickup', label: 'Pickup (local)', type: 'datetime' },
              { key: 'status', label: 'Status', type: 'select', options: ['Needed', 'Booked', 'Confirmed'] },
              { key: 'details', label: 'Details', type: 'text', placeholder: 'Vehicle, driver, from → to' },
              { key: 'cost', label: 'Cost', type: 'money' },
            ],
          },
          {
            key: 'lodging', label: 'Hotels', type: 'list', span: 2, addLabel: 'Add hotel',
            fields: [
              { key: 'hotelId', label: 'Hotel', type: 'ref', ref: ['hotels'] },
              { key: 'checkIn', label: 'Check-in', type: 'date' },
              { key: 'nights', label: 'Nights', type: 'number' },
              { key: 'rooms', label: 'Rooms', type: 'text', placeholder: 'e.g. 2 crew rooms' },
              { key: 'confirmation', label: 'Confirmation #', type: 'text' },
            ],
          },
        ],
      },
      {
        title: 'Money', fields: [
          { key: 'quotePrice', label: 'Price to client', type: 'money' },
          { key: 'operatorCost', label: 'Operator cost', type: 'money' },
          { key: 'otherCosts', label: 'Other costs (catering, cars…)', type: 'money' },
          { key: 'amountPaid', label: 'Received from client', type: 'money' },
          { key: 'paymentStatus', label: 'Payment', type: 'select', options: ['Not invoiced', 'Invoiced', 'Deposit paid', 'Paid in full', 'Refunded'] },
          { key: 'paymentDue', label: 'Payment due', type: 'date' },
          { key: 'invoiceNumber', label: 'Invoice #', type: 'text' },
        ],
      },
      {
        title: 'Checklist', fields: [
          { key: 'checklist', label: 'Checklist', type: 'checklist', options: TRIP_CHECKLIST, span: 2 },
        ],
      },
      {
        title: 'Notes', fields: [
          { key: 'notes', label: 'Notes for the itinerary', type: 'textarea', span: 2 },
          { key: 'internalNotes', label: 'Private notes', type: 'textarea', span: 2 },
        ],
      },
    ],
  },

  clients: {
    label: 'Clients', singular: 'Client', icon: 'Users', group: 'People', person: true,
    title: (r) => r.name || 'Unnamed client',
    subtitle: (r) => r.company || '',
    searchKeys: ['name', 'company', 'email', 'phone', 'tags', 'notes'],
    filters: { key: 'status', options: ['Active', 'VIP', 'Prospect', 'Inactive'] },
    sections: [
      {
        title: 'Client', fields: [
          { key: 'name', label: 'Full name', type: 'text', required: true },
          { key: 'company', label: 'Company', type: 'text' },
          { key: 'status', label: 'Status', type: 'select', options: ['Active', 'VIP', 'Prospect', 'Inactive'], default: 'Active' },
          { key: 'tags', label: 'Tags', type: 'tags' },
        ],
      },
      {
        title: 'Contact', fields: [
          { key: 'phone', label: 'Mobile', type: 'phone' },
          { key: 'phone2', label: 'Other phone', type: 'phone' },
          { key: 'email', label: 'Email', type: 'email' },
          { key: 'preferredContact', label: 'Prefers', type: 'select', options: ['Call', 'Text', 'Email', 'WhatsApp', 'Through assistant'] },
          { key: 'assistantName', label: 'Assistant', type: 'text' },
          { key: 'assistantPhone', label: 'Assistant phone', type: 'phone' },
          { key: 'assistantEmail', label: 'Assistant email', type: 'email' },
          { key: 'address', label: 'Address', type: 'textarea' },
        ],
      },
      { title: 'Travel documents', fields: [...passportFields, { key: 'homeAirportId', label: 'Home airport', type: 'ref', ref: ['airports'], airport: true }] },
      {
        title: 'Preferences', fields: [
          { key: 'aircraftCategories', label: 'Preferred aircraft size', type: 'multiselect', options: AIRCRAFT_CATEGORIES, span: 2 },
          { key: 'preferredAircraft', label: 'Favourite aircraft / operators', type: 'text', span: 2 },
          ...preferenceFields,
        ],
      },
      {
        title: 'Billing', fields: [
          { key: 'billingName', label: 'Bill to', type: 'text' },
          { key: 'billingEmail', label: 'Billing email', type: 'email' },
          { key: 'paymentTerms', label: 'Payment terms', type: 'select', options: ['Prepaid', 'Wire before departure', 'Net 7', 'Net 15', 'Net 30', 'Card on file'] },
          { key: 'referralSource', label: 'Referred by', type: 'text' },
          { key: 'billingAddress', label: 'Billing address', type: 'textarea', span: 2 },
        ],
      },
      { title: 'Notes', fields: [{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }] },
    ],
    related: [
      { type: 'passengers', field: 'clientIds', label: 'Usual passengers' },
      { type: 'trips', field: 'clientId', label: 'Trips' },
    ],
  },

  passengers: {
    label: 'Passengers', singular: 'Passenger', icon: 'UserRound', group: 'People', person: true,
    title: (r) => r.name || 'Unnamed passenger',
    subtitle: (r) => r.relationship || '',
    searchKeys: ['name', 'relationship', 'email', 'phone', 'notes'],
    sections: [
      {
        title: 'Passenger', fields: [
          { key: 'name', label: 'Full name (as on passport)', type: 'text', required: true },
          { key: 'clientIds', label: 'Travels with', type: 'refs', ref: ['clients'] },
          { key: 'relationship', label: 'Relationship', type: 'text', suggestions: ['Spouse', 'Partner', 'Child', 'Parent', 'Friend', 'Assistant', 'Colleague', 'Security', 'Nanny', 'Staff'] },
          { key: 'phone', label: 'Phone', type: 'phone' },
          { key: 'email', label: 'Email', type: 'email' },
        ],
      },
      { title: 'Travel documents', fields: passportFields },
      { title: 'Preferences', fields: preferenceFields },
      { title: 'Notes', fields: [{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }] },
    ],
    related: [{ type: 'trips', field: 'passengerIds', label: 'Trips' }],
  },

  crew: {
    label: 'Crew', singular: 'Crew member', icon: 'IdCard', group: 'People', person: true,
    title: (r) => r.name || 'Unnamed crew',
    subtitle: (r) => [r.role, r.aircraftTypes?.join(', ')].filter(Boolean).join(' · '),
    searchKeys: ['name', 'role', 'aircraftTypes', 'email', 'phone', 'notes'],
    filters: { key: 'role', options: ['Captain', 'First Officer', 'Flight Attendant', 'Mechanic'] },
    sections: [
      {
        title: 'Crew member', fields: [
          { key: 'name', label: 'Full name', type: 'text', required: true },
          { key: 'role', label: 'Role', type: 'select', options: ['Captain', 'First Officer', 'Flight Attendant', 'Flight Engineer', 'Mechanic', 'Other'] },
          { key: 'operatorId', label: 'Operator', type: 'ref', ref: ['operators'] },
          { key: 'status', label: 'Status', type: 'select', options: ['Active', 'Freelance', 'Inactive'], default: 'Active' },
          { key: 'phone', label: 'Phone', type: 'phone' },
          { key: 'email', label: 'Email', type: 'email' },
          { key: 'homeBaseId', label: 'Home base', type: 'ref', ref: ['airports'], airport: true },
          { key: 'languages', label: 'Languages', type: 'tags' },
          ratingField,
          { key: 'dayRate', label: 'Day rate', type: 'money' },
        ],
      },
      {
        title: 'Licences & qualifications', fields: [
          { key: 'aircraftTypes', label: 'Type ratings / qualified on', type: 'tags', span: 2, placeholder: 'e.g. G650, CL-350' },
          { key: 'certificate', label: 'Pilot certificate', type: 'select', options: ['ATP', 'Commercial', 'Private', 'Not a pilot'] },
          { key: 'certificateNumber', label: 'Certificate number', type: 'text', sensitive: true },
          { key: 'medicalClass', label: 'Medical', type: 'select', options: ['First class', 'Second class', 'Third class', 'Not required'] },
          { key: 'medicalExpiry', label: 'Medical expires', type: 'date', expiry: true },
          { key: 'totalHours', label: 'Total hours', type: 'number' },
          { key: 'picHours', label: 'PIC hours', type: 'number' },
        ],
      },
      {
        title: 'Certifications', fields: [
          {
            key: 'certifications', label: 'Certifications', type: 'list', span: 2, addLabel: 'Add certification',
            fields: [
              { key: 'name', label: 'Certification', type: 'text', suggestions: CERT_NAMES },
              { key: 'detail', label: 'Aircraft / detail', type: 'text' },
              { key: 'issued', label: 'Completed', type: 'date' },
              { key: 'expires', label: 'Expires', type: 'date', expiry: true },
            ],
          },
        ],
      },
      { title: 'Travel documents', fields: passportFields.filter((f) => !['knownTraveler', 'redress'].includes(f.key)) },
      { title: 'Notes', fields: [{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }] },
    ],
    related: [{ type: 'trips', field: 'crewIds', label: 'Trips' }],
  },

  aircraft: {
    label: 'Aircraft', singular: 'Aircraft', icon: 'PlaneTakeoff', group: 'Fleet',
    title: (r) => r.tailNumber || 'No tail number',
    subtitle: (r) => [r.make, r.model, r.seats ? `${r.seats} seats` : ''].filter(Boolean).join(' · '),
    searchKeys: ['tailNumber', 'make', 'model', 'category', 'amenities', 'notes'],
    filters: { key: 'category', options: AIRCRAFT_CATEGORIES },
    sections: [
      {
        title: 'Aircraft', fields: [
          { key: 'tailNumber', label: 'Tail number', type: 'text', required: true, upper: true },
          { key: 'operatorId', label: 'Operator', type: 'ref', ref: ['operators'] },
          { key: 'make', label: 'Make', type: 'text', placeholder: 'Gulfstream' },
          { key: 'model', label: 'Model', type: 'text', placeholder: 'G650ER' },
          { key: 'category', label: 'Category', type: 'select', options: AIRCRAFT_CATEGORIES },
          { key: 'status', label: 'Status', type: 'select', options: ['Available', 'In maintenance', 'Inactive'], default: 'Available' },
          { key: 'year', label: 'Year of manufacture', type: 'number' },
          { key: 'refurbYear', label: 'Interior refurbished', type: 'number' },
          { key: 'serialNumber', label: 'Serial number', type: 'text' },
          { key: 'homeBaseId', label: 'Home base', type: 'ref', ref: ['airports'], airport: true },
        ],
      },
      {
        title: 'Cabin', fields: [
          { key: 'seats', label: 'Passenger seats', type: 'number' },
          { key: 'sleeps', label: 'Sleeps', type: 'number' },
          { key: 'seating', label: 'Seating layout', type: 'textarea', span: 2, placeholder: 'e.g. 4-seat club, 4-seat conference group, 3-place divan' },
          { key: 'lavatory', label: 'Lavatory', type: 'select', options: ['Enclosed, private', 'Enclosed', 'Partially enclosed', 'None'] },
          { key: 'flightAttendant', label: 'Flight attendant', type: 'select', options: ['Always', 'On request', 'No'] },
          { key: 'wifi', label: 'Wi-Fi', type: 'select', options: ['Starlink', 'Ka-band', 'Ku-band', 'Gogo Avance', 'Air-to-ground', 'None'] },
          { key: 'cabinHeightFt', label: 'Cabin height (ft)', type: 'number' },
          { key: 'amenities', label: 'Features', type: 'multiselect', span: 2, options: ['Stand-up cabin', 'Hot galley', 'Microwave', 'Espresso', 'Wine chiller', 'Shower', 'Private bedroom', 'Divan (lie-flat)', 'Club seating', 'Conference table', 'Entertainment system', 'Satellite phone', 'Bluetooth audio', 'Pets allowed', 'Smoking allowed', 'Baggage accessible in flight'] },
        ],
      },
      {
        title: 'Performance & pricing', fields: [
          { key: 'rangeNm', label: 'Range (nm)', type: 'number' },
          { key: 'cruiseKts', label: 'Cruise speed (kts)', type: 'number' },
          { key: 'baggageCuFt', label: 'Baggage (cu ft)', type: 'number' },
          { key: 'hourlyRate', label: 'Hourly rate', type: 'money' },
          { key: 'insuranceExpiry', label: 'Insurance expires', type: 'date', expiry: true },
        ],
      },
      { title: 'Notes', fields: [{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }] },
    ],
    related: [{ type: 'trips', field: 'aircraftId', label: 'Trips' }],
  },

  operators: {
    label: 'Operators', singular: 'Operator', icon: 'Building2', group: 'Fleet',
    title: (r) => r.name || 'Unnamed operator',
    subtitle: (r) => (r.safetyRatings || []).join(' · '),
    searchKeys: ['name', 'certificate', 'safetyRatings', 'notes'],
    sections: [
      {
        title: 'Operator', fields: [
          { key: 'name', label: 'Name', type: 'text', required: true },
          { key: 'certificate', label: 'Air carrier certificate', type: 'text', placeholder: 'Part 135 certificate #' },
          { key: 'baseId', label: 'Main base', type: 'ref', ref: ['airports'], airport: true },
          ratingField,
          { key: 'dispatchPhone', label: '24/7 dispatch', type: 'phone' },
          { key: 'email', label: 'Email', type: 'email' },
          { key: 'website', label: 'Website', type: 'url' },
          { key: 'paymentTerms', label: 'Payment terms', type: 'text' },
        ],
      },
      {
        title: 'Safety & insurance', fields: [
          { key: 'safetyRatings', label: 'Safety ratings', type: 'multiselect', span: 2, options: ['ARGUS Gold', 'ARGUS Gold+', 'ARGUS Platinum', 'Wyvern Registered', 'Wyvern Wingman', 'IS-BAH', 'IS-BAO Stage 1', 'IS-BAO Stage 2', 'IS-BAO Stage 3'] },
          { key: 'auditExpiry', label: 'Safety audit expires', type: 'date', expiry: true },
          { key: 'insuranceCarrier', label: 'Insurance carrier', type: 'text' },
          { key: 'liabilityLimit', label: 'Liability limit', type: 'money' },
          { key: 'insuranceExpiry', label: 'Insurance expires', type: 'date', expiry: true },
        ],
      },
      { title: 'People', fields: [contactRows] },
      { title: 'Notes', fields: [{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }] },
    ],
    related: [
      { type: 'aircraft', field: 'operatorId', label: 'Aircraft' },
      { type: 'crew', field: 'operatorId', label: 'Crew' },
      { type: 'trips', field: 'operatorId', label: 'Trips' },
    ],
  },

  airports: {
    label: 'Airports', singular: 'Airport', icon: 'TowerControl', group: 'Directory',
    title: (r) => [r.icao, r.name].filter(Boolean).join(' · ') || 'Airport',
    subtitle: (r) => [r.city, r.region, r.country].filter(Boolean).join(', '),
    searchKeys: ['icao', 'iata', 'otherCodes', 'name', 'city', 'country'],
    sort: (a, b) => (a.icao || '').localeCompare(b.icao || ''),
    sections: [
      {
        title: 'Airport', fields: [
          { key: 'icao', label: 'ICAO', type: 'text', required: true, upper: true },
          { key: 'iata', label: 'IATA', type: 'text', upper: true },
          { key: 'otherCodes', label: 'Other / former codes', type: 'text', upper: true },
          { key: 'name', label: 'Name', type: 'text', span: 2 },
          { key: 'city', label: 'City', type: 'text' },
          { key: 'region', label: 'State / region', type: 'text' },
          { key: 'country', label: 'Country', type: 'text' },
          { key: 'timezone', label: 'Time zone', type: 'text', placeholder: 'e.g. America/New_York' },
          { key: 'runwayFt', label: 'Longest runway (ft)', type: 'number' },
          { key: 'elevationFt', label: 'Elevation (ft)', type: 'number' },
        ],
      },
      {
        title: 'Operations', fields: [
          { key: 'customs', label: 'Customs', type: 'select', options: ['Airport of entry', 'Landing rights', 'User fee', 'On request', 'None'] },
          { key: 'slots', label: 'Slots / PPR required', type: 'boolean' },
          { key: 'curfew', label: 'Curfew / noise rules', type: 'text', span: 2 },
          { key: 'notes', label: 'Notes', type: 'textarea', span: 2 },
        ],
      },
    ],
    related: [
      { type: 'fbos', field: 'airportId', label: 'FBOs' },
      { type: 'caterers', field: 'airportIds', label: 'Caterers' },
      { type: 'transport', field: 'airportIds', label: 'Ground transportation' },
      { type: 'hotels', field: 'airportIds', label: 'Hotels' },
    ],
  },

  fbos: {
    label: 'FBOs', singular: 'FBO', icon: 'Warehouse', group: 'Directory',
    title: (r) => r.name || 'Unnamed FBO',
    searchKeys: ['name', 'chain', 'phone', 'notes'],
    sections: [
      {
        title: 'FBO', fields: [
          { key: 'name', label: 'Name', type: 'text', required: true },
          { key: 'airportId', label: 'Airport', type: 'ref', ref: ['airports'], airport: true },
          { key: 'chain', label: 'Network', type: 'text', suggestions: ['Signature', 'Atlantic', 'Jet Aviation', 'Million Air', 'Sheltair', 'Clay Lacy', 'Modern Aviation', 'Cutter', 'Independent'] },
          { key: 'phone', label: 'Front desk', type: 'phone' },
          { key: 'email', label: 'Email', type: 'email' },
          { key: 'frequency', label: 'Radio frequency', type: 'text' },
          { key: 'hours', label: 'Hours', type: 'text', placeholder: '24/7' },
          ratingField,
          { key: 'address', label: 'Address', type: 'textarea', span: 2 },
          { key: 'amenities', label: 'Amenities', type: 'multiselect', span: 2, options: ['Crew lounge', 'Crew cars', 'Snooze rooms', 'Hangar', 'Customs on site', 'Catering on site', 'Showers', 'Conference room', 'De-icing', 'Lav service', 'Pet friendly', 'Car-to-plane access'] },
          { key: 'fees', label: 'Fees & handling', type: 'textarea', span: 2 },
        ],
      },
      { title: 'People', fields: [contactRows] },
      { title: 'Notes', fields: [{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }] },
    ],
  },

  caterers: {
    label: 'Catering', singular: 'Caterer', icon: 'UtensilsCrossed', group: 'Directory',
    title: (r) => r.name || 'Unnamed caterer',
    searchKeys: ['name', 'city', 'specialties', 'notes'],
    sections: [
      {
        title: 'Caterer', fields: [
          { key: 'name', label: 'Name', type: 'text', required: true },
          { key: 'airportIds', label: 'Delivers to', type: 'refs', ref: ['airports'], airport: true },
          { key: 'city', label: 'City', type: 'text' },
          { key: 'phone', label: 'Phone', type: 'phone' },
          { key: 'email', label: 'Order email', type: 'email' },
          { key: 'website', label: 'Website / menu', type: 'url' },
          { key: 'leadTimeHours', label: 'Lead time (hours)', type: 'number' },
          { key: 'hours', label: 'Hours', type: 'text' },
          { key: 'minimumOrder', label: 'Minimum order', type: 'money' },
          ratingField,
          { key: 'specialties', label: 'Specialties', type: 'tags', span: 2 },
          { key: 'dietary', label: 'Can do', type: 'multiselect', options: DIETARY, span: 2 },
        ],
      },
      { title: 'Notes', fields: [{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }] },
    ],
  },

  transport: {
    label: 'Transportation', singular: 'Transportation company', icon: 'Car', group: 'Directory',
    title: (r) => r.name || 'Unnamed company',
    subtitle: (r) => (r.kinds || []).join(' · '),
    searchKeys: ['name', 'city', 'kinds', 'notes'],
    sections: [
      {
        title: 'Company', fields: [
          { key: 'name', label: 'Name', type: 'text', required: true },
          { key: 'kinds', label: 'Services', type: 'multiselect', span: 2, options: ['Sedan', 'SUV', 'Sprinter', 'Limousine', 'Executive protection', 'Helicopter transfer', 'Rental car', 'Luggage van'] },
          { key: 'airportIds', label: 'Serves', type: 'refs', ref: ['airports'], airport: true },
          { key: 'city', label: 'City', type: 'text' },
          { key: 'dispatchPhone', label: 'Dispatch', type: 'phone' },
          { key: 'email', label: 'Email', type: 'email' },
          { key: 'website', label: 'Website', type: 'url' },
          ratingField,
        ],
      },
      { title: 'People', fields: [contactRows] },
      { title: 'Notes', fields: [{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }] },
    ],
  },

  hotels: {
    label: 'Hotels', singular: 'Hotel', icon: 'BedDouble', group: 'Directory',
    title: (r) => r.name || 'Unnamed hotel',
    subtitle: (r) => r.city || '',
    searchKeys: ['name', 'city', 'notes'],
    sections: [
      {
        title: 'Hotel', fields: [
          { key: 'name', label: 'Name', type: 'text', required: true },
          { key: 'airportIds', label: 'Near', type: 'refs', ref: ['airports'], airport: true },
          { key: 'city', label: 'City', type: 'text' },
          { key: 'phone', label: 'Phone', type: 'phone' },
          { key: 'email', label: 'Email', type: 'email' },
          { key: 'crewRate', label: 'Crew rate / night', type: 'money' },
          ratingField,
          { key: 'address', label: 'Address', type: 'textarea', span: 2 },
          { key: 'notes', label: 'Notes', type: 'textarea', span: 2 },
        ],
      },
    ],
  },

  reminders: {
    label: 'Reminders', singular: 'Reminder', icon: 'BellRing', group: 'Operations', hidden: true,
    title: (r) => r.title || 'Reminder',
    searchKeys: ['title', 'notes', 'kind'],
    sections: [
      {
        title: 'Reminder', fields: [
          { key: 'title', label: 'What', type: 'text', required: true, span: 2, placeholder: 'e.g. Book catering for the Smith trip' },
          { key: 'dueAt', label: 'When', type: 'datetime', required: true },
          { key: 'kind', label: 'Type', type: 'select', options: ['Call', 'Email', 'Catering', 'Ground transport', 'Follow-up', 'Payment', 'Documents', 'Other'], default: 'Follow-up' },
          { key: 'relatedId', label: 'About', type: 'ref', ref: ['trips', 'clients', 'passengers', 'crew', 'aircraft', 'operators', 'caterers', 'transport', 'fbos'] },
          { key: 'notify', label: 'Send a notification', type: 'boolean', default: true },
          { key: 'notifyBefore', label: 'Notify', type: 'select', options: ['At time', '15 min before', '1 hour before', '1 day before'], default: 'At time' },
          { key: 'repeat', label: 'Repeat', type: 'select', options: ['Never', 'Daily', 'Weekly', 'Monthly', 'Yearly'], default: 'Never' },
          { key: 'done', label: 'Done', type: 'boolean' },
          { key: 'notes', label: 'Notes', type: 'textarea', span: 2 },
        ],
      },
    ],
  },
};

export const TYPES = Object.keys(ENTITIES);
// Record types that exist but are not edited through generic forms.
export const SYSTEM_TYPES = ['files', 'settings'];

export function fieldsOf(type) {
  const e = ENTITIES[type];
  return e ? e.sections.flatMap((s) => s.fields) : [];
}

export function sensitiveFields(type) {
  return fieldsOf(type).filter((f) => f.sensitive).map((f) => f.key);
}

export function firstLegDate(trip) {
  const legs = (trip.legs || []).filter((l) => l.departs).map((l) => l.departs).sort();
  return legs[0] || null;
}

export function lastLegDate(trip) {
  const legs = (trip.legs || []).map((l) => l.arrives || l.departs).filter(Boolean).sort();
  return legs[legs.length - 1] || null;
}

export const NOTIFY_OFFSET_MIN = { 'At time': 0, '15 min before': 15, '1 hour before': 60, '1 day before': 1440 };

// "2026-12-14T09:30" (wall-clock time, no zone) -> Date in this machine's zone.
export function parseLocal(s) {
  if (!s) return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(s);
  if (!m) return null;
  return new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0));
}

export function toLocalString(d, withTime = true) {
  const p = (n) => String(n).padStart(2, '0');
  const date = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  return withTime ? `${date}T${p(d.getHours())}:${p(d.getMinutes())}` : date;
}

export function nextRepeat(s, repeat) {
  const d = parseLocal(s);
  if (!d) return s;
  if (repeat === 'Daily') d.setDate(d.getDate() + 1);
  else if (repeat === 'Weekly') d.setDate(d.getDate() + 7);
  else if (repeat === 'Monthly') d.setMonth(d.getMonth() + 1);
  else if (repeat === 'Yearly') d.setFullYear(d.getFullYear() + 1);
  else return s;
  return toLocalString(d, s.length > 10);
}
