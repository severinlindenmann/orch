// Serve the repository root. This preview loads the actual product markup and code.
(async()=>{
 const root=new URL('../../../../',location.href),asset=p=>new URL(p,root).href;
 try{
  const response=await fetch(asset('publish/web/portal.html'));if(!response.ok)throw Error('Portal source unavailable');
  let page=await response.text();
  for(const [from,to] of [['style.css','admin.css'],['look.css','look.css'],['look.js','look-bundle.js'],['kit.js','admin-kit.js'],['portal.js','portal.js']])page=page.replaceAll('/admin/'+from,asset('publish/web/'+to));
  page=page.replace('<head>','<head><link rel="stylesheet" href="'+asset('workspace/src/orch_ui/static/tokens.css')+'">')
   .replace('<script src="'+asset('publish/web/admin-kit.js')+'"','<script src="'+new URL('portal-demo.js',location.href).href+'"></script><script src="'+asset('publish/web/admin-kit.js')+'"')
   .replace('__PUBLISH_URL__','https://publish.example.test').replace('Private network only','Preview · demo data');
  document.open();document.write(page);document.close();
 }catch{document.querySelector('[role=status]').textContent='Could not load the preview. Serve the repository root and reload this page.'}
})();
