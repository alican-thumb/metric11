SELECT source, count(*) FILTER (WHERE kind='signup') AS signups,
       count(*) FILTER (WHERE kind='vote') AS first_votes,
       count(*) FILTER (WHERE kind='vote' AND same_signup) AS converted_signups
FROM (
  SELECT signup_source AS source, 'signup' AS kind, false AS same_signup FROM users
  UNION ALL
  SELECT f.first_vote_source, 'vote', u.signup_source=f.first_vote_source
  FROM fan_picks f JOIN users u ON u.id=f.user_id
) events WHERE source IS NOT NULL GROUP BY source ORDER BY source;
