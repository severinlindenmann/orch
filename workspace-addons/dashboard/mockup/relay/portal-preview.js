// Render the product source, not a parallel screen implementation. Serve the repository root.
(async()=>{
 const root=new URL('../../../../',location.href);
 try{
  const response=await fetch(new URL('relay/web/portal.html',root));if(!response.ok)throw Error('Portal source unavailable');
  let page=await response.text();
  page=page.replaceAll('/admin/widgets.css',new URL('workspace/src/orch_ui/static/widgets.css',root).href)
   .replaceAll('/admin/style.css',new URL('relay/web/style.css',root).href)
   .replaceAll('/admin/look.css',new URL('relay/web/look.css',root).href)
   .replaceAll('/admin/look.js',new URL('relay/web/look-bundle.js',root).href)
   .replaceAll('/admin/kit.js',new URL('relay/web/kit.js',root).href)
   .replace('<head>','<head><link rel="stylesheet" href="'+new URL('workspace/src/orch_ui/static/tokens.css',root).href+'">')
   .replace("try{token=sessionStorage.getItem('orch_admin')||''}catch{}","token='demo';")
   .replace('<script src="'+new URL('relay/web/kit.js',root).href+'">','<script src="'+new URL('portal-demo.js',location.href).href+'"></script><script src="'+new URL('relay/web/kit.js',root).href+'">')
   .replace('Private network only','Preview · demo data');
  document.open();document.write(page);document.close();
 }catch{document.querySelector('[role=status]').textContent='Could not load the preview. Serve the repository root and reload this page.'}
})();
