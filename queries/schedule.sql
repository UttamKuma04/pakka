-- Tomorrow's schedule by technician: every working window, including open slots and slots being offered.
SELECT t.name AS technician,
       tw.window_start || ':00-' || tw.window_start + 2 || ':00' AS "window",
       c.name AS customer,
       c.phone,
       c.area,
       COALESCE(v.appliance, s.appliance) AS appliance,
       v.problem,
       v.landmark,
       CASE WHEN s.state IS NULL THEN 'open'
            WHEN s.state = 'booked' THEN v.status
            ELSE 'being offered' END AS visit_status,
       COALESCE(s.reason,
                (SELECT wc.name || CASE o.result WHEN 'asking' THEN ' is being asked about this time'
                                                 ELSE ' was asked, and a person is deciding' END
                 FROM offers o JOIN waiting_list w ON w.id = o.waiting_id JOIN customers wc ON wc.id = w.customer_id
                 WHERE (o.day, o.window_start) = (tw.day, tw.window_start) AND o.result IN ('asking', 'with_human')
                 ORDER BY o.result LIMIT 1),
                tw.open_reason, 'Free: no customer has this time') AS reason
FROM day_status d
JOIN technician_windows tw ON tw.day = d.day
JOIN technicians t ON t.id = tw.technician_id
LEFT JOIN schedule s ON (s.technician_id, s.day, s.window_start) = (tw.technician_id, tw.day, tw.window_start)
     AND NOT (s.state = 'held' AND s.expires_at < now())  -- a hold that ran out is a free slot
LEFT JOIN visits v ON v.id = s.visit_id AND s.state = 'booked'
LEFT JOIN customers c ON c.id = v.customer_id
WHERE d.label = 'tomorrow'
ORDER BY t.name, tw.window_start;
