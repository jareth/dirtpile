// Terms of use and privacy: plain text, linked from the footer. Changes here are terms
// changes: update UPDATED (and project-history.md, Design) with them.
import { site } from "./data.js";
import { html, setHTML } from "./html.js";
import { setTitle, view } from "./router.js";

export const CONTACT = "hello@dirtpile.au";
export const PORTFOLIO = "https://jareth.vanbone.com";
const UPDATED = "23 December 2026";

export function renderTerms() {
  setTitle("Terms and privacy");
  const mail = html`<a href="mailto:${CONTACT}">${CONTACT}</a>`;
  setHTML(view, html`
    <div class="head"><h1>Terms <span class="soft">and</span> privacy</h1>
      <p>Last updated ${UPDATED}</p></div>
    <div class="terms">
      <h2>About Dirtpile</h2>
      <p>Dirtpile is a free, independent project by <a href="${PORTFOLIO}">Jareth</a> for finding new Australian
        music. It is not made, endorsed or supported by the ABC or triple j. triple j and triple j Unearthed
        are trade marks of the Australian Broadcasting Corporation. By using the site you agree to these terms.</p>

      <h2>Where the information comes from</h2>
      <p>Artist details and radio airplay are collected from public <a href="https://www.abc.net.au/triplejunearthed/">triple j
        Unearthed</a> pages, slowly and following the site's robots.txt, then processed into the lists you see here.
        It was last updated ${site.home.builtAt.slice(0, 10)}, so it can be out of date,
        incomplete or wrong. Check Unearthed for the current details.</p>
      <p>Freshness, related artists and styles suggested by Sounds Like are worked out automatically from that
        information. They are not reviews, recommendations or anyone's opinion of an artist.</p>

      <h2>Artists' work</h2>
      <p>Artist names, descriptions and tags belong to the artists. Dirtpile does not host music, artwork or reviews:
        it links to each artist's Unearthed page to listen, see artwork and read reviews. Reviewers are not named
        here.</p>

      <h2>Corrections and removal</h2>
      <p>If you are an artist (or represent one) and something about you is wrong, or you'd rather not be listed,
        email ${mail}. Changes you make on Unearthed reach Dirtpile when the data is next updated; removal requests
        are acted on as soon as practical.</p>

      <h2>Privacy</h2>
      <p>Dirtpile has no accounts, cookies, analytics, advertising or tracking, and the pages load nothing from
        other sites. Your browser remembers the last few artist pages you opened, to show the trail on artist
        pages; this stays in your browser and is forgotten when you close the tab.</p>
      <p>Like any website, the hosting provider keeps standard server logs (such as IP address, pages requested
        and browser type) for security and running the site. They are not used to identify or profile visitors.
        If you email, your address and message are used only to reply.</p>

      <h2>No guarantees</h2>
      <p>Dirtpile is provided as it is, without any promise that it is accurate, complete or available. To the
        extent the law allows, its maker is not liable for any loss from using it or relying on it. Nothing here
        limits rights you have under the Australian Consumer Law.</p>

      <h2>Links</h2>
      <p>Links to Unearthed and artists' own sites go to sites Dirtpile doesn't control; their own terms apply there.</p>

      <h2>Changes</h2>
      <p>These terms may change as the site does; the date above shows the latest version. Questions: ${mail}.</p>
    </div>`);
}
