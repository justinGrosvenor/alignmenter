# Alignmenter website

Use Node.js 22 or later. From this directory, run `npm ci` and `npm run dev`
to preview the homepage. Edit the sections in `components/` and the metadata
in `app/layout.tsx`.

Run `npm run lint` and `npm run build` to check the site. The build exports
static files to `out/`. The `npm run export` command is an alias for the build.

Set `NEXT_PUBLIC_SITE_URL` for sitemap and robots URLs. Set
`NEXT_PUBLIC_GA_MEASUREMENT_ID` to enable analytics.
